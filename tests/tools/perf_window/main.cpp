// A full-screen window whose every picture carries a unique number (perf/PLAN.md, D and I).
//
//     fc_perf_window --seconds 120 --fps 60 --log present.csv [--beep]
//
// Output frame rate alone proves nothing: a file can report 60 fps and be full of
// duplicates. This draws a changing frame id as the same barcode the synthetic source uses,
// and logs when each id was presented, so a decoded recording can be compared with what was
// actually on screen.
//
// `--beep` adds a white flash and a 1 kHz tone on every whole second, for A/V drift. The
// tone is placed with the audio device's own clock, so what drifts is the recorder.
//
// The barcode runs along the bottom edge: monitoring overlays such as RivaTuner draw in the
// top-left corner of every 3D window, which is where the synthetic source puts it.
//
// `--static` draws one picture and holds it: a desktop on which nothing changes.
//
// Escape closes it early. Test-only; links no engine code beyond the clock.

#include "core/timing/qpc_clock.h"

#include <windows.h>
// Must follow windows.h.
#include <audioclient.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi1_3.h>
#include <mmdeviceapi.h>
#include <wrl/client.h>

#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <memory>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {

using Microsoft::WRL::ComPtr;

constexpr char kShader[] = R"(
cbuffer Frame : register(b0) { uint id; uint flash; float seconds; float height; };
float4 vs(uint v : SV_VertexID) : SV_Position {
    return float4(v == 2 ? 3 : -1, v == 1 ? 3 : -1, 0, 1);
}
float4 ps(float4 p : SV_Position) : SV_Target {
    if (p.y >= height - 16 && p.x < 384) {
        uint bit = 23 - (uint)p.x / 16;
        return ((id >> bit) & 1) ? float4(1,1,1,1) : float4(0,0,0,1);
    }
    if (flash) return float4(1,1,1,1);
    float2 q = p.xy + float2(seconds * 480, seconds * 170);
    float3 c = 0.32 + 0.18 * sin(float3(0.021, 0.017, 0.013) * q.x + float3(0.011, 0.019, 0.023) * q.y);
    float2 cell = floor(q / 24);
    c += 0.12 * (frac(sin(dot(cell, float2(12.9898, 78.233))) * 43758.5) - 0.5);
    return float4(c, 1);
}
)";

struct Constants {
    std::uint32_t id;
    std::uint32_t flash;
    float seconds;
    float height;
};

struct Row {
    std::uint32_t id;
    std::int64_t qpc_ns;
};

std::atomic<bool> g_stop{false};

int fail(const char* what, HRESULT hr) {
    std::fprintf(stderr, "fc_perf_window: %s failed (0x%08lX)\n", what, static_cast<unsigned long>(hr));
    return 1;
}

LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message == WM_SETCURSOR) {
        SetCursor(nullptr);
        return TRUE;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

/// Plays a 50 ms tone on each whole second after `t0_ns`, positioned by `IAudioClock`.
void beep_loop(std::int64_t t0_ns) {
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) {
        return;
    }
    {
        ComPtr<IMMDeviceEnumerator> enumerator;
        ComPtr<IMMDevice> device;
        ComPtr<IAudioClient> client;
        ComPtr<IAudioRenderClient> render;
        ComPtr<IAudioClock> clock;
        WAVEFORMATEX* format = nullptr;
        UINT32 capacity = 0;
        UINT64 clock_rate = 0;
        if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&enumerator))) ||
            FAILED(enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &device)) ||
            FAILED(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, &client)) ||
            FAILED(client->GetMixFormat(&format)) ||
            FAILED(client->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 1'000'000, 0, format, nullptr)) ||
            FAILED(client->GetBufferSize(&capacity)) || FAILED(client->GetService(IID_PPV_ARGS(&render))) ||
            FAILED(client->GetService(IID_PPV_ARGS(&clock))) || FAILED(clock->GetFrequency(&clock_rate)) ||
            FAILED(client->Start())) {
            std::fprintf(stderr, "fc_perf_window: no audio; the beep is off\n");
        } else {
            const auto rate = static_cast<double>(format->nSamplesPerSec);
            const UINT32 channels = format->nChannels;
            std::uint64_t written = 0;
            while (!g_stop.load(std::memory_order_acquire)) {
                UINT32 padding = 0;
                UINT64 position = 0;
                UINT64 position_qpc = 0;
                if (FAILED(client->GetCurrentPadding(&padding)) ||
                    FAILED(clock->GetPosition(&position, &position_qpc))) {
                    break;
                }
                const UINT32 free_frames = capacity - padding;
                BYTE* data = nullptr;
                if (free_frames > 0 && SUCCEEDED(render->GetBuffer(free_frames, &data))) {
                    auto* samples = reinterpret_cast<float*>(data);
                    const double played = static_cast<double>(position) / static_cast<double>(clock_rate);
                    for (UINT32 i = 0; i < free_frames; ++i) {
                        // When this frame will reach the device, on the QPC timeline.
                        const double at_s = (static_cast<double>(position_qpc) * 1e-7) +
                                            ((static_cast<double>(written + i) / rate) - played) -
                                            (static_cast<double>(t0_ns) * 1e-9);
                        const double phase = at_s - std::floor(at_s);
                        const float value = (at_s >= 0 && phase < 0.05)
                                                ? static_cast<float>(0.08 * std::sin(6283.18530718 * phase))
                                                : 0.0F;
                        for (UINT32 c = 0; c < channels; ++c) {
                            samples[(i * channels) + c] = value;
                        }
                    }
                    static_cast<void>(render->ReleaseBuffer(free_frames, 0));
                    written += free_frames;
                }
                Sleep(20);
            }
            static_cast<void>(client->Stop());
        }
        CoTaskMemFree(format);
    }
    CoUninitialize();
}

int run(int argc, char** argv) {
    double seconds = 10;
    int fps = 60;
    bool beep = false;
    bool hold = false;
    std::string log_path;
    for (int i = 1; i < argc; ++i) {
        const std::string_view arg{argv[i]};
        const char* next = i + 1 < argc ? argv[i + 1] : "";
        if (arg == "--seconds") {
            seconds = std::strtod(next, nullptr);
        } else if (arg == "--fps") {
            fps = static_cast<int>(std::strtol(next, nullptr, 10));
        } else if (arg == "--log") {
            log_path = next;
        } else if (arg == "--beep") {
            beep = true;
        } else if (arg == "--static") {
            hold = true;
        }
    }
    if (fps <= 0 || seconds <= 0) {
        return 2;
    }

    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    const int width = GetSystemMetrics(SM_CXSCREEN);
    const int height = GetSystemMetrics(SM_CYSCREEN);

    WNDCLASSEXW cls{};
    cls.cbSize = sizeof(cls);
    cls.lpfnWndProc = window_proc;
    cls.hInstance = GetModuleHandleW(nullptr);
    cls.lpszClassName = L"FcPerfWindow";
    RegisterClassExW(&cls);
    HWND window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, cls.lpszClassName,
                                  L"FrameCapture perf window", WS_POPUP, 0, 0, width, height, nullptr, nullptr,
                                  cls.hInstance, nullptr);
    if (window == nullptr) {
        return fail("CreateWindowEx", HRESULT_FROM_WIN32(GetLastError()));
    }

    DXGI_SWAP_CHAIN_DESC desc{};
    desc.BufferDesc.Width = static_cast<UINT>(width);
    desc.BufferDesc.Height = static_cast<UINT>(height);
    desc.BufferDesc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = 3;
    desc.OutputWindow = window;
    desc.Windowed = TRUE;
    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;

    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain> chain;
    HRESULT last = S_OK;
    const auto failed = [&last](HRESULT result) {
        last = result;
        return FAILED(result);
    };
    if (failed(D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                                             D3D11_SDK_VERSION, &desc, &chain, &device, nullptr, &context))) {
        return fail("D3D11CreateDeviceAndSwapChain", last);
    }

    ComPtr<ID3DBlob> vs_code;
    ComPtr<ID3DBlob> ps_code;
    ComPtr<ID3D11VertexShader> vs;
    ComPtr<ID3D11PixelShader> ps;
    ComPtr<ID3D11Buffer> constants;
    const D3D11_BUFFER_DESC buffer_desc{sizeof(Constants), D3D11_USAGE_DEFAULT, D3D11_BIND_CONSTANT_BUFFER, 0, 0, 0};
    if (failed(D3DCompile(kShader, sizeof(kShader) - 1, nullptr, nullptr, nullptr, "vs", "vs_5_0", 0, 0, &vs_code,
                          nullptr)) ||
        failed(D3DCompile(kShader, sizeof(kShader) - 1, nullptr, nullptr, nullptr, "ps", "ps_5_0", 0, 0, &ps_code,
                          nullptr)) ||
        failed(device->CreateVertexShader(vs_code->GetBufferPointer(), vs_code->GetBufferSize(), nullptr, &vs)) ||
        failed(device->CreatePixelShader(ps_code->GetBufferPointer(), ps_code->GetBufferSize(), nullptr, &ps)) ||
        failed(device->CreateBuffer(&buffer_desc, nullptr, &constants))) {
        return fail("shader setup", last);
    }

    ShowWindow(window, SW_SHOWNOACTIVATE);
    HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    if (timer == nullptr) {
        return fail("CreateWaitableTimerEx", HRESULT_FROM_WIN32(GetLastError()));
    }

    std::vector<Row> rows;
    rows.reserve(static_cast<std::size_t>((seconds + 1) * fps));
    const double period_ns = 1e9 / fps;
    const std::int64_t t0 = fc::timing::qpc_now_ns() + 200'000'000;
    std::thread audio;
    if (beep) {
        audio = std::thread(beep_loop, t0);
    }

    const D3D11_VIEWPORT viewport{0, 0, static_cast<float>(width), static_cast<float>(height), 0, 1};
    std::int64_t index = 0;
    int status = 0;
    for (;;) {
        MSG message{};
        while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE) != 0) {
            DispatchMessageW(&message);
        }
        const std::int64_t due = t0 + static_cast<std::int64_t>(static_cast<double>(index) * period_ns);
        const std::int64_t now = fc::timing::qpc_now_ns();
        if (static_cast<double>(due - t0) * 1e-9 >= seconds || (GetAsyncKeyState(VK_ESCAPE) & 0x8000) != 0) {
            break;
        }
        if (due > now) {
            LARGE_INTEGER relative{};
            relative.QuadPart = -((due - now) / 100);
            SetWaitableTimer(timer, &relative, 0, nullptr, nullptr, FALSE);
            WaitForSingleObject(timer, 1000);
        }

        const Constants frame{static_cast<std::uint32_t>(index), beep && (index % fps) < 2 ? 1U : 0U,
                              static_cast<float>(static_cast<double>(index) / fps), static_cast<float>(height)};
        context->UpdateSubresource(constants.Get(), 0, nullptr, &frame, 0, 0);
        ComPtr<ID3D11Texture2D> back;
        ComPtr<ID3D11RenderTargetView> target;
        if (failed(chain->GetBuffer(0, IID_PPV_ARGS(&back))) ||
            failed(device->CreateRenderTargetView(back.Get(), nullptr, &target))) {
            status = fail("back buffer", last);
            break;
        }
        context->OMSetRenderTargets(1, target.GetAddressOf(), nullptr);
        context->RSSetViewports(1, &viewport);
        context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        context->VSSetShader(vs.Get(), nullptr, 0);
        context->PSSetShader(ps.Get(), nullptr, 0);
        context->PSSetConstantBuffers(0, 1, constants.GetAddressOf());
        context->Draw(3, 0);
        const std::int64_t presented = fc::timing::qpc_now_ns();
        if (failed(chain->Present(0, 0))) {
            status = fail("Present", last);
            break;
        }
        rows.push_back(Row{frame.id, presented});
        if (hold) {
            const std::int64_t end = t0 + static_cast<std::int64_t>(seconds * 1e9);
            while (fc::timing::qpc_now_ns() < end && (GetAsyncKeyState(VK_ESCAPE) & 0x8000) == 0) {
                while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE) != 0) {
                    DispatchMessageW(&message);
                }
                Sleep(50);
            }
            break;
        }

        // The id is the time slot, not a count, so a late frame skips ids rather than
        // sliding everything after it.
        const auto elapsed = static_cast<double>(fc::timing::qpc_now_ns() - t0);
        index = std::max(index + 1, static_cast<std::int64_t>(elapsed / period_ns));
    }

    g_stop.store(true, std::memory_order_release);
    if (audio.joinable()) {
        audio.join();
    }
    CloseHandle(timer);
    DestroyWindow(window);
    if (!log_path.empty()) {
        std::FILE* opened = nullptr;
        const errno_t error = fopen_s(&opened, log_path.c_str(), "w");
        const std::unique_ptr<std::FILE, int (*)(std::FILE*)> out{opened, &std::fclose};
        if (error != 0 || out == nullptr) {
            std::fprintf(stderr, "fc_perf_window: could not write %s\n", log_path.c_str());
            return 1;
        }
        std::fprintf(out.get(), "id,present_qpc_ns\n");
        for (const Row& row : rows) {
            std::fprintf(out.get(), "%u,%lld\n", row.id, static_cast<long long>(row.qpc_ns));
        }
    }
    return status;
}

} // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fc_perf_window: %s\n", e.what());
        return 1;
    }
}
