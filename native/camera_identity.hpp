#pragma once
#include <cstddef>

namespace facelock {
void verify_camera_binding(int fd, const char* expected);
}

// Queries camera capabilities without starting a stream. Returns zero on success.
extern "C" int nf_probe_ir_device(const char* device, char* out, std::size_t capacity);
