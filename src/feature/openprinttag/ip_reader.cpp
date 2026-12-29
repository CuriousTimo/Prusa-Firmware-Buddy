/// @file
#include "ip_reader.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstring>
#include <optional>

#include <anfc/modbus.hpp>
#include <common/http/httpc.hpp>
#include <common/http/socket.hpp>
#include <config_store/store_instance.hpp>
#include <feature/openprinttag/request_manager.hpp>
#include <freertos/timing.hpp>
#include <ini_handler.h>
#include <logging/log.hpp>
#include <lwip/ip4_addr.h>
#include <modbus/traits.hpp>
#include <random/random.h>
#include <timing.h>

LOG_COMPONENT_REF(OpenPrintTag);

namespace buddy::openprinttag {

namespace {
    constexpr uint16_t reader_port = 80;

    /// Has to be shorter than Manager::request_timeout_ms
    constexpr uint8_t socket_timeout_s = 3;

    /// How often we ask for news when nothing is going on
    constexpr uint32_t idle_interval_ms = 1000;

    /// How often we ask while waiting for an answer that did not come right away
    constexpr uint32_t busy_interval_ms = 200;

    constexpr uint32_t loop_interval_ms = 50;

    std::atomic<bool> connected = false;

    /// Passes messages between Manager and the network.
    /// Manager calls read/write with its mutex locked, so these only touch buffers.
    /// The network communication happens in exchange().
    class IpReader final : public anfc::modbus::Client, private http::ConnectionFactory, private http::Request {
    public:
        bool read(anfc::Device, anfc::modbus::Event &event) final {
            event = event_;
            event_.size = 0;
            return true;
        }

        bool write(anfc::Device, const anfc::modbus::Request &request) final {
            if (request_.size) {
                return false; // Manager keeps the request and tries again later
            }
            request_ = request;
            return true;
        }

        bool write(anfc::Device, const anfc::modbus::AcceptEvent &accept) final {
            accept_ = accept;
            return true;
        }

        void step() {
            const uint32_t now = ticks_ms();
            const bool has_data = request_.size || accept_.size;
            const bool waiting = waiting_since_.has_value() && ticks_diff(now, *waiting_since_) < Manager::request_timeout_ms;
            const uint32_t interval = !connected ? idle_interval_ms : has_data ? 0
                : waiting                                                      ? busy_interval_ms
                                                                               : idle_interval_ms;

            // Do not fetch another event before the previous one is processed
            if (event_.size || ticks_diff(now, last_exchange_) < static_cast<int32_t>(interval)) {
                return;
            }

            const uint32_t ip = config_store().openprinttag_reader_ip.get();
            if (ip != ip_) {
                ip_ = ip;
                invalidate();
            }

            const bool ok = ip_ != 0 && exchange();
            if (!ok) {
                invalidate();
            }
            if (ok != connected) {
                log_info(OpenPrintTag, "reader %s", ok ? "connected" : "disconnected");
                connected = ok;
            }
            last_exchange_ = ticks_ms();
        }

    private:
        [[nodiscard]] bool exchange() {
            // Compose the body
            body_size_ = 0;
            const auto append = [this](const void *data, size_t size) {
                memcpy(body_.data() + body_size_, data, size);
                body_size_ += size;
            };
            const Bytes accept = ::modbus::payload(accept_);
            const Bytes request = ::modbus::payload(request_);
            const uint8_t accept_size = accept.size();
            append(&session_, sizeof(session_));
            append(&accept_size, sizeof(accept_size));
            append(accept.data(), accept.size());
            append(request.data(), request.size());

            http::HttpClient client { *this };
            auto result = client.send(*this);
            auto *response = std::get_if<http::Response>(&result);
            if (!response || response->status != http::Status::Ok) {
                // Request and accept stay in the buffers and get sent again
                return false;
            }

            const auto read = response->read_all(reinterpret_cast<uint8_t *>(event_.data.data()), sizeof(event_.data));
            const auto *size = std::get_if<size_t>(&read);
            if (!size) {
                event_.size = 0;
                return false;
            }
            event_.size = *size;

            if (request_.size) {
                waiting_since_ = ticks_ms();
            } else if (event_.size) {
                waiting_since_ = std::nullopt;
            }
            request_.size = 0;
            accept_.size = 0;

            if (!response->can_keep_alive) {
                invalidate();
            }
            return true;
        }

    private: // http::ConnectionFactory
        std::variant<http::Connection *, http::Error> connection() final {
            if (!socket_) {
                ip4_addr_t addr { ip_ };
                ip4addr_ntoa_r(&addr, host_.data(), host_.size());
                socket_.emplace(socket_timeout_s);
                if (const auto err = socket_->connection(host_.data(), reader_port)) {
                    socket_.reset();
                    return *err;
                }
            }
            return &*socket_;
        }
        const char *host() final { return host_.data(); }
        void invalidate() final { socket_.reset(); }

    private: // http::Request
        const char *url() const final { return "/api/v1/nfc"; }
        http::ContentType content_type() const final { return http::ContentType::ApplicationOctetStream; }
        http::Method method() const final { return http::Method::Post; }
        const char *connection() const final { return "keep-alive"; }
        std::optional<std::span<const uint8_t>> fixed_body() const final { return std::span { body_.data(), body_size_ }; }

    private:
        anfc::modbus::Request request_ {};
        anfc::modbus::AcceptEvent accept_ {};
        anfc::modbus::Event event_ {};

        std::array<uint8_t, sizeof(uint32_t) + 1 + sizeof(anfc::modbus::AcceptEvent::data) + sizeof(anfc::modbus::Request::data)> body_;
        size_t body_size_ = 0;

        std::optional<http::socket_con> socket_;
        std::array<char, IP4ADDR_STRLEN_MAX> host_ {};
        uint32_t ip_ = 0;

        const uint32_t session_ = rand_u();
        uint32_t last_exchange_ = ticks_ms();
        std::optional<uint32_t> waiting_since_;
    };

    int ini_callback(void *user, const char *section, const char *name, const char *value) {
        if (strcmp(section, "openprinttag") == 0 && strcmp(name, "reader") == 0) {
            ip4_addr_t addr;
            if (!ip4addr_aton(value, &addr)) {
                return 0;
            }
            *static_cast<std::optional<uint32_t> *>(user) = addr.addr;
        }
        return 1;
    }
} // namespace

bool ip_reader_connected() {
    return connected;
}

bool ip_reader_load_settings() {
    std::optional<uint32_t> ip;
    if (!ini_load_file(ini_callback, &ip) || !ip) {
        return false;
    }
    config_store().openprinttag_reader_ip.set(*ip);
    return true;
}

void ip_reader_task() {
    static IpReader reader;
    while (true) {
        std::ignore = manager().step(reader);
        reader.step();
        freertos::delay(loop_interval_ms);
    }
}

} // namespace buddy::openprinttag
