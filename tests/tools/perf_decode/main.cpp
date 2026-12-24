// Reads a recording back for perf/analyze.py.
//
//     fc_perf_decode recording.mp4 video.csv audio.csv
//
// Every decoded frame's time, frame id and brightness, and the time of every tone onset.
// Uses the engine's own FFmpeg build, and streams: a 30-minute file must not be held in
// memory (BUG-018).

#include "core/ffmpeg/av_raii.h"
#include "synthetic_source.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <exception>
#include <memory>
#include <span>
#include <vector>

namespace {

using File = std::unique_ptr<std::FILE, int (*)(std::FILE*)>;

struct FormatCloser {
    void operator()(AVFormatContext* context) const noexcept {
        avformat_close_input(&context);
    }
};

File open_csv(const char* path) {
    std::FILE* out = nullptr;
    if (fopen_s(&out, path, "w") != 0) {
        out = nullptr;
    }
    return File{out, &std::fclose};
}

/// Every sixteenth row and pixel is plenty to tell a flash from a pattern.
double sampled_luma(const AVFrame* frame) {
    std::uint64_t sum = 0;
    std::uint64_t count = 0;
    for (int y = 256; y < frame->height - 32; y += 16) {
        const std::uint8_t* row = frame->data[0] + (static_cast<std::ptrdiff_t>(y) * frame->linesize[0]);
        for (int x = 0; x < frame->width; x += 16) {
            sum += row[x];
            ++count;
        }
    }
    return count == 0 ? 0.0 : static_cast<double>(sum) / static_cast<double>(count);
}

/// Finds the first loud sample after at least 300 ms of quiet.
class OnsetDetector {
public:
    void feed(const AVFrame* frame, double start_s, std::FILE* out) {
        const auto* samples = reinterpret_cast<const float*>(frame->data[0]);
        for (int i = 0; i < frame->nb_samples; ++i) {
            const double at = start_s + (static_cast<double>(i) / frame->sample_rate);
            if (std::fabs(samples[i]) < 0.01F) {
                continue;
            }
            if (at - last_loud_ > 0.3) {
                std::fprintf(out, "%.6f\n", at);
            }
            last_loud_ = at;
        }
    }

private:
    double last_loud_ = -1.0;
};

int run(int argc, char** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "usage: fc_perf_decode <recording> <video.csv> <audio.csv>\n");
        return 2;
    }
    AVFormatContext* opened = nullptr;
    if (avformat_open_input(&opened, argv[1], nullptr, nullptr) < 0) {
        std::fprintf(stderr, "cannot open %s\n", argv[1]);
        return 1;
    }
    const std::unique_ptr<AVFormatContext, FormatCloser> format{opened};
    if (avformat_find_stream_info(format.get(), nullptr) < 0) {
        return 1;
    }

    const File video_csv = open_csv(argv[2]);
    const File audio_csv = open_csv(argv[3]);
    if (!video_csv || !audio_csv) {
        return 1;
    }
    std::fprintf(video_csv.get(), "pts_s,id,luma,key\n");
    std::fprintf(audio_csv.get(), "onset_s\n");

    const int indices[2] = {av_find_best_stream(format.get(), AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0),
                            av_find_best_stream(format.get(), AVMEDIA_TYPE_AUDIO, -1, -1, nullptr, 0)};
    fc::ff::CodecContext decoders[2];
    for (int kind = 0; kind < 2; ++kind) {
        if (indices[kind] < 0) {
            continue;
        }
        const AVCodecParameters* parameters = format->streams[indices[kind]]->codecpar;
        const AVCodec* codec = avcodec_find_decoder(parameters->codec_id);
        if (codec == nullptr || !decoders[kind].alloc(codec) ||
            avcodec_parameters_to_context(decoders[kind].get(), parameters) < 0) {
            return 1;
        }
        // Half the machine. Analysis runs after the measurement, never during it.
        decoders[kind].get()->thread_count = kind == 0 ? 8 : 1;
        if (avcodec_open2(decoders[kind].get(), codec, nullptr) < 0) {
            return 1;
        }
    }

    fc::ff::Packet packet;
    fc::ff::Frame frame;
    if (!packet.alloc() || !frame.alloc()) {
        return 1;
    }
    std::vector<std::uint8_t> strip;
    OnsetDetector onsets;
    std::int64_t frames = 0;

    const auto drain = [&](int kind) {
        const AVRational base = format->streams[indices[kind]]->time_base;
        while (avcodec_receive_frame(decoders[kind].get(), frame.get()) >= 0) {
            const double at = static_cast<double>(frame->best_effort_timestamp) * av_q2d(base);
            if (kind == 1) {
                onsets.feed(frame.get(), at, audio_csv.get());
                continue;
            }
            const auto width = static_cast<std::size_t>(frame->width);
            strip.assign(width * fc::test::kBarcodeCell, 0);
            // `fc_perf_window` draws it along the bottom edge.
            const int top = frame->height - fc::test::kBarcodeCell;
            for (int y = 0; y < fc::test::kBarcodeCell; ++y) {
                std::copy_n(frame->data[0] + (static_cast<std::ptrdiff_t>(top + y) * frame->linesize[0]), width,
                            strip.data() + (static_cast<std::size_t>(y) * width));
            }
            const auto id = fc::test::decode_barcode_from_luma(strip, frame->width, fc::test::kBarcodeCell);
            std::fprintf(video_csv.get(), "%.6f,%lld,%.1f,%d\n", at,
                         id.has_value() ? static_cast<long long>(*id) : -1LL, sampled_luma(frame.get()),
                         (frame->flags & AV_FRAME_FLAG_KEY) != 0 ? 1 : 0);
            ++frames;
        }
    };

    while (av_read_frame(format.get(), packet.get()) >= 0) {
        for (int kind = 0; kind < 2; ++kind) {
            if (packet->stream_index == indices[kind] && avcodec_send_packet(decoders[kind].get(), packet.get()) >= 0) {
                drain(kind);
            }
        }
        packet.unref();
    }
    for (int kind = 0; kind < 2; ++kind) {
        if (indices[kind] >= 0 && avcodec_send_packet(decoders[kind].get(), nullptr) >= 0) {
            drain(kind);
        }
    }

    const auto stream_seconds = [&](int kind) {
        if (indices[kind] < 0) {
            return 0.0;
        }
        const AVStream* stream = format->streams[indices[kind]];
        return static_cast<double>(stream->duration) * av_q2d(stream->time_base);
    };
    std::printf("{\"frames\": %lld, \"video_s\": %.4f, \"audio_s\": %.4f, \"bitrate\": %lld}\n",
                static_cast<long long>(frames), stream_seconds(0), stream_seconds(1),
                static_cast<long long>(format->bit_rate));
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "fc_perf_decode: %s\n", e.what());
        return 1;
    }
}
