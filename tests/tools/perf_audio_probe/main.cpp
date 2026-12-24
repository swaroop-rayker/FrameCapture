// When does Windows say a tone reached the loopback stream?
//
//     fc_perf_audio_probe <seconds> > onsets.csv
//
// Prints the QPC time of every tone onset, straight from `IAudioCaptureClient::GetBuffer`,
// with none of the engine's timeline in between. Run beside `fc_perf_window --beep`, it
// says how much of an audio offset seen in a recording belongs to the test tone.

#include "core/timing/qpc_clock.h"

#include <windows.h>
// Must follow windows.h.
#include <audioclient.h>
#include <mmdeviceapi.h>
#include <wrl/client.h>

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

using Microsoft::WRL::ComPtr;

int main(int argc, char** argv) {
    const double seconds = argc > 1 ? std::strtod(argv[1], nullptr) : 10.0;
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) {
        return 1;
    }
    ComPtr<IMMDeviceEnumerator> enumerator;
    ComPtr<IMMDevice> device;
    ComPtr<IAudioClient> client;
    ComPtr<IAudioCaptureClient> capture;
    WAVEFORMATEX* format = nullptr;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&enumerator))) ||
        FAILED(enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &device)) ||
        FAILED(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, &client)) ||
        FAILED(client->GetMixFormat(&format)) ||
        FAILED(client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 2'000'000, 0, format,
                                  nullptr)) ||
        FAILED(client->GetService(IID_PPV_ARGS(&capture))) || FAILED(client->Start())) {
        std::fprintf(stderr, "loopback capture did not start\n");
        return 1;
    }
    const double rate = format->nSamplesPerSec;
    const UINT32 channels = format->nChannels;
    std::printf("onset_qpc_ns\n");
    double quiet_s = 1.0; // since the last loud sample
    const std::int64_t end = fc::timing::qpc_now_ns() + static_cast<std::int64_t>(seconds * 1e9);
    while (fc::timing::qpc_now_ns() < end) {
        BYTE* data = nullptr;
        UINT32 frames = 0;
        DWORD flags = 0;
        UINT64 qpc = 0;
        while (capture->GetBuffer(&data, &frames, &flags, nullptr, &qpc) == S_OK) {
            const auto* samples = reinterpret_cast<const float*>(data);
            for (UINT32 i = 0; i < frames; ++i) {
                const float value = (flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0
                                        ? 0.0F
                                        : std::fabs(samples[static_cast<std::size_t>(i) * channels]);
                if (value > 0.005F) {
                    if (quiet_s > 0.2) {
                        std::printf("%lld\n", static_cast<long long>((static_cast<double>(qpc) * 100.0) +
                                                                     (static_cast<double>(i) / rate * 1e9)));
                    }
                    quiet_s = 0;
                } else {
                    quiet_s += 1.0 / rate;
                }
            }
            static_cast<void>(capture->ReleaseBuffer(frames));
        }
        Sleep(5);
    }
    static_cast<void>(client->Stop());
    CoTaskMemFree(format);
    return 0;
}
