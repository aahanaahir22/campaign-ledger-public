#include "storage.hpp"

#include <array>
#include <bit>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <sys/file.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <unistd.h>

namespace ledger {
namespace {

constexpr std::string_view log_magic = "CLDGR001";
constexpr std::string_view checkpoint_magic = "CLCHK001";
constexpr std::size_t identity_size = 16;
constexpr std::size_t log_header_size = log_magic.size() + identity_size;
constexpr std::size_t max_record_size = 2 * max_id_bytes + 13;
constexpr std::string_view log_name = "events.wal";
constexpr std::string_view checkpoint_name = "checkpoint.bin";

[[noreturn]] void io_error(const std::string& operation) {
    const int error = errno;
    throw std::system_error(error, std::generic_category(), operation);
}

int checked_fd(int fd, const std::string& description) {
    if (fd < 0) io_error(description);
    return fd;
}

void sync_fd(int fd, const std::string& description) {
    while (::fsync(fd) < 0) {
        if (errno != EINTR) io_error(description);
    }
}

void write_all(int fd, std::string_view buffer) {
    while (!buffer.empty()) {
        const auto size = ::write(fd, buffer.data(), buffer.size());
        if (size < 0 && errno == EINTR) continue;
        if (size < 0) io_error("write");
        if (size == 0) throw std::runtime_error("write returned zero bytes");
        buffer.remove_prefix(static_cast<std::size_t>(size));
    }
}

std::uint64_t file_size(int fd) {
    struct stat status {};
    if (::fstat(fd, &status) < 0) io_error("stat storage file");
    if (!S_ISREG(status.st_mode) || status.st_size < 0) {
        throw std::runtime_error("storage entry is not a regular file");
    }
    return static_cast<std::uint64_t>(status.st_size);
}

std::string random_identity() {
    std::string identity(identity_size, '\0');
    std::size_t offset = 0;
    while (offset < identity.size()) {
        const auto size = ::getrandom(identity.data() + offset, identity.size() - offset, 0);
        if (size < 0 && errno == EINTR) continue;
        if (size < 0) io_error("generate log identity");
        if (size == 0) throw std::runtime_error("getrandom returned zero bytes");
        offset += static_cast<std::size_t>(size);
    }
    return identity;
}

void publish(int directory, const char* target, const char* temporary, std::string_view data,
             bool checkpoint) {
    // The directory lock makes a temporary file from a prior process safe to reuse.
    if (::unlinkat(directory, temporary, 0) < 0 && errno != ENOENT) io_error("remove stale temporary file");
    File fd(checked_fd(::openat(directory, temporary, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600),
                       "create temporary file"));
    write_all(fd.get(), data);
    sync_fd(fd.get(), "sync temporary file");
    if (checkpoint) fault_point("checkpoint-before-rename");
    if (::renameat(directory, temporary, directory, target) < 0) io_error("publish file");
    if (checkpoint) fault_point("checkpoint-after-rename");
    sync_fd(directory, "sync storage directory");
}

int lock_directory(const std::filesystem::path& path) {
    std::filesystem::create_directory(path);
    const int fd = checked_fd(::open(path.c_str(), O_DIRECTORY | O_RDONLY | O_CLOEXEC), "open data directory");
    if (::flock(fd, LOCK_EX | LOCK_NB) < 0) {
        const int error = errno;
        ::close(fd);
        errno = error;
        if (error == EWOULDBLOCK) throw std::runtime_error("data directory is busy");
        io_error("lock data directory");
    }
    return fd;
}

int open_log(int directory) {
    constexpr int flags = O_RDWR | O_APPEND | O_CLOEXEC | O_NOFOLLOW;
    int fd = ::openat(directory, log_name.data(), flags);
    if (fd < 0 && errno == ENOENT) {
        // A checkpoint without its WAL represents a missing database, not a fresh one.
        struct stat status {};
        if (::fstatat(directory, checkpoint_name.data(), &status, AT_SYMLINK_NOFOLLOW) == 0) {
            throw std::runtime_error("checkpoint exists but its WAL is missing");
        }
        if (errno != ENOENT) io_error("check for an existing checkpoint");
        publish(directory, log_name.data(), "events.tmp", std::string(log_magic) + random_identity(), false);
        fd = ::openat(directory, log_name.data(), flags);
    }
    return checked_fd(fd, "open WAL");
}

std::uint32_t crc32(std::string_view bytes) {
    static constexpr auto table = [] {
        std::array<std::uint32_t, 256> result{};
        for (std::uint32_t i = 0; i < result.size(); ++i) {
            auto value = i;
            for (int bit = 0; bit < 8; ++bit) value = (value >> 1) ^ ((value & 1) ? 0xedb88320U : 0U);
            result[i] = value;
        }
        return result;
    }();
    std::uint32_t result = 0xffffffffU;
    for (unsigned char byte : bytes) result = (result >> 8) ^ table[(result ^ byte) & 0xffU];
    return result ^ 0xffffffffU;
}

template <class UInt>
void put(std::string& buffer, UInt value) {
    for (std::size_t index = 0; index < sizeof(UInt); ++index) {
        buffer.push_back(static_cast<char>(value & 0xffU));
        value = static_cast<UInt>(value >> 8);
    }
}

void put_id(std::string& buffer, std::string_view id) {
    put(buffer, static_cast<std::uint16_t>(id.size()));
    buffer.append(id);
}

class Decoder {
public:
    explicit Decoder(std::string_view remaining) : remaining_(remaining) {}

    std::string_view take(std::size_t bytes) {
        if (bytes > remaining_.size()) throw std::runtime_error("truncated storage payload");
        const auto value = remaining_.substr(0, bytes);
        remaining_.remove_prefix(bytes);
        return value;
    }

    template <class UInt>
    UInt number() {
        std::uint64_t result = 0;
        std::size_t shift = 0;
        for (unsigned char byte : take(sizeof(UInt))) {
            result |= static_cast<std::uint64_t>(byte) << shift;
            shift += 8;
        }
        return static_cast<UInt>(result);
    }

    std::string id() {
        const auto size = number<std::uint16_t>();
        if (size == 0 || size > max_id_bytes) throw std::runtime_error("invalid ID in storage");
        return std::string(take(size));
    }

    std::size_t remaining() const { return remaining_.size(); }

private:
    std::string_view remaining_;
};

void encode_event(std::string& buffer, std::string_view id, const Event& event) {
    put_id(buffer, id);
    put_id(buffer, event.campaign);
    put(buffer, static_cast<std::uint8_t>(event.type));
    put(buffer, std::bit_cast<std::uint64_t>(event.time));
}

Record decode_event(Decoder& decoder) {
    auto id = decoder.id();
    auto campaign = decoder.id();
    const auto type = decoder.number<std::uint8_t>();
    if (type > static_cast<std::uint8_t>(Type::conversion)) throw std::runtime_error("invalid event type in storage");
    const auto time = std::bit_cast<std::int64_t>(decoder.number<std::uint64_t>());
    (void)bucket_start(time);
    return {std::move(id), {std::move(campaign), static_cast<Type>(type), time}};
}

std::string read_file(int fd) {
    const auto size = file_size(fd);
    if (size > std::string().max_size() || size > static_cast<std::uint64_t>(std::numeric_limits<ssize_t>::max())) {
        throw std::runtime_error("checkpoint exceeds addressable size");
    }
    std::string data(static_cast<std::size_t>(size), '\0');
    std::size_t offset = 0;
    while (offset < data.size()) {
        const auto count = ::read(fd, data.data() + offset, data.size() - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) io_error("read checkpoint");
        if (count == 0) throw std::runtime_error("checkpoint truncated while reading");
        offset += static_cast<std::size_t>(count);
    }
    return data;
}

void read_exact(std::istream& input, char* destination, std::size_t size) {
    if (!input.read(destination, static_cast<std::streamsize>(size))) {
        throw std::runtime_error("unexpected end or read failure in WAL");
    }
}

} // namespace

File::~File() {
    if (fd_ >= 0) ::close(fd_);
}

void fault_point(std::string_view name) {
    const char* selected = std::getenv("CAMPAIGN_LEDGER_TEST_CRASH");
    if (selected != nullptr && name == selected) {
        ::raise(SIGKILL);
        std::abort();
    }
}

Storage::Storage(const std::filesystem::path& path)
    : directory_(lock_directory(path)), log_(open_log(directory_.get())) {
    recover();
}

std::uint64_t Storage::frame_bytes(const Record& record) {
    return 25 + record.id.size() + record.event.campaign.size();
}

void Storage::append(const Record& record) {
    std::string payload;
    encode_event(payload, record.id, record.event);
    std::string frame;
    put(frame, static_cast<std::uint32_t>(payload.size()));
    const auto length_crc = crc32(frame);
    put(frame, length_crc);
    frame += payload;
    put(frame, crc32(payload));
    write_all(log_.get(), frame);
    position_ += frame.size();
}

void Storage::sync() {
    sync_fd(log_.get(), "sync WAL before acknowledgement");
    if (!directory_synced_) {
        // A prior process may have published the new WAL but died before syncing its name.
        sync_fd(directory_.get(), "sync WAL directory before acknowledgement");
        File parent(checked_fd(::openat(directory_.get(), "..", O_DIRECTORY | O_RDONLY | O_CLOEXEC),
                               "open data directory parent"));
        sync_fd(parent.get(), "sync data directory parent before acknowledgement");
        directory_synced_ = true;
    }
}

bool Storage::load_checkpoint(std::uint64_t log_size) {
    const int fd = ::openat(directory_.get(), checkpoint_name.data(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0 && errno == ENOENT) return false;
    File checkpoint(checked_fd(fd, "open checkpoint"));
    const auto data = read_file(checkpoint.get());
    if (!std::string_view(data).starts_with(checkpoint_magic)) {
        throw std::runtime_error("invalid or incompatible checkpoint format");
    }
    Decoder framing(data);
    framing.take(checkpoint_magic.size());
    const auto expected_crc = framing.number<std::uint32_t>();
    const auto payload = framing.take(framing.remaining());
    if (crc32(payload) != expected_crc) throw std::runtime_error("checkpoint checksum mismatch");

    Decoder contents(payload);
    if (contents.take(identity_size) != identity_) throw std::runtime_error("checkpoint belongs to a different WAL");
    const auto offset = contents.number<std::uint64_t>();
    if (offset < log_header_size || offset > log_size) throw std::runtime_error("checkpoint WAL offset is out of bounds");

    const auto events = contents.number<std::uint64_t>();
    if (events > contents.remaining() / 15) throw std::runtime_error("invalid checkpoint event count");
    state.events.reserve(static_cast<std::size_t>(events));
    for (std::uint64_t i = 0; i < events; ++i) {
        auto record = decode_event(contents);
        if (!state.events.emplace(std::move(record.id), std::move(record.event)).second) {
            throw std::runtime_error("duplicate ID in checkpoint");
        }
    }
    const auto buckets = contents.number<std::uint64_t>();
    if (buckets > events) throw std::runtime_error("invalid checkpoint bucket count");
    std::uint64_t remaining_events = events;
    for (std::uint64_t i = 0; i < buckets; ++i) {
        auto campaign = contents.id();
        const auto time = std::bit_cast<std::int64_t>(contents.number<std::uint64_t>());
        if (time % minute != 0) throw std::runtime_error("unaligned bucket in checkpoint");
        Counts counts{};
        for (auto& count : counts) {
            count = contents.number<std::uint64_t>();
            if (count > remaining_events) throw std::runtime_error("invalid checkpoint aggregate");
            remaining_events -= count;
        }
        if (!state.buckets[std::move(campaign)].emplace(time, counts).second) {
            throw std::runtime_error("duplicate bucket in checkpoint");
        }
    }
    if (remaining_events != 0 || contents.remaining() != 0) throw std::runtime_error("inconsistent checkpoint");
    position_ = offset;
    return true;
}

void Storage::recover() {
    const auto size = file_size(log_.get());
    // Open the existing descriptor as a buffered read stream, with its own offset.
    std::ifstream input("/proc/self/fd/" + std::to_string(log_.get()), std::ios::binary);
    if (!input) throw std::runtime_error("open buffered WAL reader");
    std::array<char, log_header_size> header{};
    read_exact(input, header.data(), header.size());
    const std::string_view header_bytes(header.data(), header.size());
    if (!header_bytes.starts_with(log_magic)) throw std::runtime_error("invalid or incompatible WAL format");
    identity_ = header_bytes.substr(log_magic.size());
    position_ = log_header_size;
    if (load_checkpoint(size)) input.seekg(static_cast<std::streamoff>(position_));
    if (!input) throw std::runtime_error("seek to checkpoint WAL position");

    while (position_ < size) {
        constexpr std::size_t frame_header_size = 8;
        if (size - position_ < frame_header_size) break;
        std::array<char, frame_header_size> bytes{};
        read_exact(input, bytes.data(), bytes.size());
        const std::string_view framing(bytes.data(), bytes.size());
        Decoder frame(framing);
        const auto length = frame.number<std::uint32_t>();
        if (frame.number<std::uint32_t>() != crc32(framing.substr(0, 4)) ||
            length < 15 || length > max_record_size) {
            throw std::runtime_error("invalid WAL frame header at byte " + std::to_string(position_));
        }
        const auto frame_size = frame_header_size + length + sizeof(std::uint32_t);
        if (size - position_ < frame_size) break;
        std::array<char, max_record_size + 4> data{};
        read_exact(input, data.data(), length + 4);
        const std::string_view payload(data.data(), length);
        Decoder checksum(std::string_view(data.data() + length, 4));
        if (crc32(payload) != checksum.number<std::uint32_t>()) {
            throw std::runtime_error("WAL checksum mismatch at byte " + std::to_string(position_));
        }
        Decoder record(payload);
        auto decoded = decode_event(record);
        if (record.remaining() != 0) throw std::runtime_error("extra data in WAL frame");
        state.apply(std::move(decoded));
        position_ += frame_size;
        ++replayed_;
    }

    if (position_ != size) {
        if (::ftruncate(log_.get(), static_cast<off_t>(position_)) < 0) io_error("repair incomplete WAL tail");
        sync_fd(log_.get(), "sync WAL tail repair");
        repaired_ = size - position_;
    }
}

void Storage::checkpoint() {
    sync();
    std::string payload = identity_;
    put(payload, position_);
    put(payload, static_cast<std::uint64_t>(state.events.size()));
    for (const auto& [id, event] : state.events) encode_event(payload, id, event);
    put(payload, static_cast<std::uint64_t>(state.bucket_count()));
    for (const auto& [campaign, times] : state.buckets) {
        for (const auto& [time, counts] : times) {
            put_id(payload, campaign);
            put(payload, std::bit_cast<std::uint64_t>(time));
            for (const auto count : counts) put(payload, count);
        }
    }
    std::string file(checkpoint_magic);
    put(file, crc32(payload));
    file += payload;
    publish(directory_.get(), checkpoint_name.data(), "checkpoint.tmp", file, true);
}

} // namespace ledger
