// How many of a 60 fps window's pictures does Windows Graphics Capture deliver?
//
//     fc_perf_wgc_probe <seconds> [min-update-interval-ms]
//
// Counts frames and nothing else: no copy, no conversion, no encoder. Set beside the same
// count from the engine, it separates what the capture API withholds from what the engine
// loses. Omit the interval to leave the system's default, which is what the engine does.

#include <windows.h>
// Must follow windows.h.
#include <d3d11.h>
#include <dxgi1_2.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>

#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Foundation.Metadata.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <winrt/Windows.Graphics.DirectX.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <mutex>
#include <vector>

namespace wgc = winrt::Windows::Graphics::Capture;
namespace dx = winrt::Windows::Graphics::DirectX;

namespace {

int run(int argc, char** argv) {
    const double seconds = argc > 1 ? std::strtod(argv[1], nullptr) : 10.0;
    try {
        winrt::init_apartment();
        winrt::com_ptr<ID3D11Device> device;
        winrt::check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
                                               D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
                                               device.put(), nullptr, nullptr));
        winrt::com_ptr<::IInspectable> wrapped;
        winrt::check_hresult(CreateDirect3D11DeviceFromDXGIDevice(device.as<IDXGIDevice>().get(), wrapped.put()));

        auto interop = winrt::get_activation_factory<wgc::GraphicsCaptureItem, ::IGraphicsCaptureItemInterop>();
        wgc::GraphicsCaptureItem item{nullptr};
        winrt::check_hresult(interop->CreateForMonitor(MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY),
                                                       winrt::guid_of<wgc::GraphicsCaptureItem>(),
                                                       winrt::put_abi(item)));
        const auto pool = wgc::Direct3D11CaptureFramePool::CreateFreeThreaded(
            wrapped.as<dx::Direct3D11::IDirect3DDevice>(), dx::DirectXPixelFormat::B8G8R8A8UIntNormalized, 3,
            item.Size());
        const auto session = pool.CreateCaptureSession(item);

        const bool adjustable = winrt::Windows::Foundation::Metadata::ApiInformation::IsPropertyPresent(
            winrt::name_of<wgc::GraphicsCaptureSession>(), L"MinUpdateInterval");
        if (adjustable) {
            std::printf("default MinUpdateInterval: %.4f ms\n",
                        static_cast<double>(session.MinUpdateInterval().count()) / 1e4);
            if (argc > 2) {
                session.MinUpdateInterval(winrt::Windows::Foundation::TimeSpan{
                    static_cast<std::int64_t>(std::strtod(argv[2], nullptr) * 1e4)});
                std::printf("set to: %.4f ms\n", static_cast<double>(session.MinUpdateInterval().count()) / 1e4);
            }
        } else {
            std::printf("MinUpdateInterval is not available on this Windows build\n");
        }

        std::mutex mutex;
        std::vector<std::int64_t> times;
        pool.FrameArrived([&](const wgc::Direct3D11CaptureFramePool& sender, const auto&) {
            if (const auto frame = sender.TryGetNextFrame()) {
                const std::lock_guard lock(mutex);
                times.push_back(frame.SystemRelativeTime().count());
            }
        });
        session.StartCapture();
        Sleep(static_cast<DWORD>(seconds * 1000));
        session.Close();
        pool.Close();

        const std::lock_guard lock(mutex);
        std::vector<double> gaps;
        for (std::size_t i = 1; i < times.size(); ++i) {
            gaps.push_back(static_cast<double>(times[i] - times[i - 1]) / 1e4);
        }
        std::ranges::sort(gaps);
        std::printf("frames %zu, %.2f per second", times.size(), static_cast<double>(times.size()) / seconds);
        if (!gaps.empty()) {
            std::printf(", interval ms p5 %.2f p50 %.2f p95 %.2f", gaps[gaps.size() / 20], gaps[gaps.size() / 2],
                        gaps[gaps.size() * 19 / 20]);
        }
        std::printf("\n");
    } catch (const winrt::hresult_error& error) {
        std::fprintf(stderr, "failed: 0x%08X\n", static_cast<unsigned>(error.code()));
        return 1;
    }
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fc_perf_wgc_probe: %s\n", e.what());
        return 1;
    }
}
