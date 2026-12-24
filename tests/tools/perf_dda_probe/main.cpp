// Does waiting in `AcquireNextFrame` block the rest of a D3D11 device?
//
//     fc_perf_dda_probe <seconds> <shared|separate|vblank>
//
// One thread duplicates the desktop exactly as the engine's DDA backend does. Another times
// a trivial context call every 5 ms, on the same multithread-protected device or on one of
// its own. `vblank` shares the device but waits for the display's refresh first and then asks
// with no timeout. No engine code but the clock is involved, so a difference between the two belongs to D3D.

#include "core/timing/qpc_clock.h"

#include <windows.h>
// Must follow windows.h.
#include <d3d11_4.h>
#include <dxgi1_2.h>
#include <wrl/client.h>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <string_view>
#include <thread>
#include <vector>

using Microsoft::WRL::ComPtr;

namespace {

struct Device {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
};

bool create(Device& out) {
    ComPtr<ID3D11Multithread> lock;
    if (FAILED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr,
                                 0, D3D11_SDK_VERSION, &out.device, nullptr, &out.context)) ||
        FAILED(out.context.As(&lock))) {
        return false;
    }
    lock->SetMultithreadProtected(TRUE);
    return true;
}

int run(int argc, char** argv) {
    const double seconds = argc > 1 ? std::strtod(argv[1], nullptr) : 10.0;
    const std::string_view mode{argc > 2 ? argv[2] : "shared"};
    const bool separate = mode == "separate";
    const bool on_vblank = mode == "vblank";

    Device capture;
    Device other;
    ComPtr<IDXGIDevice> dxgi;
    ComPtr<IDXGIAdapter> adapter;
    ComPtr<IDXGIOutput> output;
    ComPtr<IDXGIOutput1> output1;
    ComPtr<IDXGIOutputDuplication> duplication;
    if (!create(capture) || (separate && !create(other)) || FAILED(capture.device.As(&dxgi)) ||
        FAILED(dxgi->GetAdapter(&adapter)) || FAILED(adapter->EnumOutputs(0, &output)) || FAILED(output.As(&output1)) ||
        FAILED(output1->DuplicateOutput(capture.device.Get(), &duplication))) {
        std::fprintf(stderr, "duplication did not start\n");
        return 1;
    }

    std::atomic<bool> stop{false};
    std::atomic<int> acquired{0};
    std::thread waiter([&] {
        while (!stop.load()) {
            DXGI_OUTDUPL_FRAME_INFO info{};
            if (on_vblank && FAILED(output->WaitForVBlank())) {
                Sleep(2);
            }
            ComPtr<IDXGIResource> resource;
            if (SUCCEEDED(duplication->AcquireNextFrame(on_vblank ? 0 : 50, &info, &resource))) {
                ++acquired;
                resource.Reset();
                static_cast<void>(duplication->ReleaseFrame());
            }
        }
    });

    ID3D11DeviceContext* context = separate ? other.context.Get() : capture.context.Get();
    LARGE_INTEGER frequency{};
    QueryPerformanceFrequency(&frequency);
    std::vector<double> times;
    const std::int64_t end = fc::timing::qpc_now_ns() + static_cast<std::int64_t>(seconds * 1e9);
    while (fc::timing::qpc_now_ns() < end) {
        LARGE_INTEGER before{};
        LARGE_INTEGER after{};
        QueryPerformanceCounter(&before);
        context->Flush();
        QueryPerformanceCounter(&after);
        times.push_back(1000.0 * static_cast<double>(after.QuadPart - before.QuadPart) /
                        static_cast<double>(frequency.QuadPart));
        Sleep(5);
    }
    stop = true;
    waiter.join();

    std::ranges::sort(times);
    std::printf("%s device: %d frames acquired, %zu Flush calls, ms p50 %.3f p95 %.3f p99 %.3f max %.3f\n",
                separate ? "separate" : "shared", acquired.load(), times.size(), times[times.size() / 2],
                times[times.size() * 95 / 100], times[times.size() * 99 / 100], times.back());
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fc_perf_dda_probe: %s\n", e.what());
        return 1;
    }
}
