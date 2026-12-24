// SPEC.md §15.1's `degradation_changed`, from a real recording to a connected client.
//
// GPU TIER.
//
// The event was declared, named in the protocol, and handled by the GUI, and until 2026-12-24
// nothing sent it (BUG-063). Every test of the ladder passed, because each asks the pipeline.
// This one asks what the user's side of the pipe is told.

#include "core/capture/capture_factory.h"
#include "core/ipc/engine_service.h"
#include "core/ipc/pipe_client.h"
#include "core/logging/logger.h"

#include "synthetic_source.h"
#include "temp_dir.h"

#include <gtest/gtest.h>

#include <nlohmann/json.hpp>

#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <vector>

namespace {

TEST(DegradationEventTest, AClientIsToldWhenTheRecordingDegrades) {
    const fc::test::TempDir dir{"degradation"};
    fc::log::Config log;
    log.directory = dir.path() / "logs";
    log.session_id = "degradation0001";
    log.enable_msvc_sink = false;
    ASSERT_TRUE(fc::log::init(log).has_value());

    fc::ipc::EngineServiceSettings settings;
    settings.session_id = "degradation-event-test";
    settings.enforce_single_instance = false;
    settings.enable_heartbeat = false;
    settings.enable_shutdown_signals = false;
    // 300 ms on one write in twenty: about 65 packets a second against the 106 that 60 fps of
    // video and one audio track produce, so the queues back up whatever the build.
    settings.disk_stall_ns = 300'000'000;
    settings.capture_factory = [](ID3D11Device* device) -> fc::Result<std::unique_ptr<fc::capture::IScreenCapture>> {
        fc::test::SyntheticSource::Settings source;
        source.width = 1920;
        source.height = 1080;
        source.fps = 60;
        source.prerendered_frames = 8;
        source.pace_to_real_time = true;
        auto created = std::make_unique<fc::test::SyntheticSource>();
        FC_TRY(created->configure(source));
        FC_TRY(created->start(device, fc::capture::CaptureTarget{}));
        return std::unique_ptr<fc::capture::IScreenCapture>{std::move(created)};
    };

    fc::ipc::EngineService service;
    ASSERT_TRUE(service.start(settings).has_value());

    std::mutex mutex;
    std::condition_variable arrived;
    std::vector<nlohmann::json> events;
    fc::ipc::PipeClient client;
    fc::ipc::PipeClientSettings connection;
    connection.session_id = settings.session_id;
    ASSERT_TRUE(client
                    .connect(connection,
                             [&](fc::ipc::Event event, const nlohmann::json& body) {
                                 if (event == fc::ipc::Event::DegradationChanged) {
                                     const std::lock_guard lock(mutex);
                                     events.push_back(body);
                                     arrived.notify_all();
                                 }
                             })
                    .has_value());
    ASSERT_TRUE(client.handshake().has_value());

    nlohmann::json params;
    params["output"] = (dir.path() / "degraded.mkv").string();
    const auto started = client.request(fc::ipc::Command::StartRecord, params);
    ASSERT_TRUE(started.has_value()) << fc::error_name(started.error());
    {
        std::unique_lock lock(mutex);
        EXPECT_TRUE(arrived.wait_for(lock, std::chrono::seconds{20}, [&] { return !events.empty(); }))
            << "the recording was starved for 20 s and the client was never told";
    }

    const auto stopped = client.request(fc::ipc::Command::StopRecord);
    EXPECT_TRUE(stopped.has_value());
    client.disconnect();
    service.stop();

    const std::lock_guard lock(mutex);
    if (!events.empty()) {
        EXPECT_GT(events.front().value("rung", 0), 0);
        EXPECT_EQ(events.front().value("previous", -1), 0);
        std::printf("[ MEASURED ] first event: rung %d, %zu events in all\n", events.front().value("rung", 0),
                    events.size());
    }
    fc::log::shutdown();
}

} // namespace
