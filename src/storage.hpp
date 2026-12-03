#pragma once

#include "engine.hpp"

#include <filesystem>
#include <string>

namespace ledger {

class File {
public:
    explicit File(int fd) : fd_(fd) {}
    ~File();
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    int get() const { return fd_; }

private:
    int fd_;
};

class Storage {
public:
    explicit Storage(const std::filesystem::path& path);
    Storage(const Storage&) = delete;
    Storage& operator=(const Storage&) = delete;

    State state;
    void append(const Record& record);
    static std::uint64_t frame_bytes(const Record& record);
    void sync();
    void checkpoint();
    std::uint64_t log_bytes() const { return position_; }
    std::uint64_t replayed() const { return replayed_; }
    std::uint64_t tail_bytes_removed() const { return repaired_; }

private:
    bool load_checkpoint(std::uint64_t log_size);
    void recover();

    File directory_;
    File log_;
    std::string identity_;
    std::uint64_t position_{};
    std::uint64_t replayed_{};
    std::uint64_t repaired_{};
    bool directory_synced_{};
};

void fault_point(std::string_view name);

} // namespace ledger
