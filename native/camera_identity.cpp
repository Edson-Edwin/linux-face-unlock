#include "camera_identity.hpp"

#include <fcntl.h>
#include <linux/videodev2.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>

namespace fs = std::filesystem;

namespace {
std::string attribute(const fs::path& p) {
    std::ifstream file(p);
    std::string value;
    if (!std::getline(file, value) || value.empty() || value.size() > 255)
        throw std::runtime_error("missing camera identity attribute");
    return value;
}

// Length-independent, unambiguous encoding, including unusual USB serial bytes.
std::string hex(const std::string& value) {
    constexpr char digits[] = "0123456789abcdef";
    std::string out;
    for (unsigned char c : value) {
        out += digits[c >> 4];
        out += digits[c & 15];
    }
    return out;
}

std::string identity_from_node(const fs::path& node, const fs::path& sys) {
    const auto interface = fs::canonical(node / "device");
    if (fs::canonical(node / "subsystem") != sys / "class/video4linux" ||
        fs::canonical(interface / "driver") != sys / "bus/usb/drivers/uvcvideo" ||
        fs::canonical(interface / "subsystem") != sys / "bus/usb")
        throw std::runtime_error("unsupported physical camera");
    const auto usb = interface.parent_path();
    // The by-path link selects the port; the identity also distinguishes sensors
    // on composite devices and detects a different serial at the same port.
    return "usb1:" + hex(attribute(usb / "idVendor")) + ":" + hex(attribute(usb / "idProduct"))
        + ":" + hex(attribute(usb / "serial")) + ":" + hex(attribute(interface / "bInterfaceNumber"))
        + ":" + hex(attribute(node / "index"));
}

std::string identity(int fd) {
    struct stat opened{};
    if (fstat(fd, &opened) != 0 || !S_ISCHR(opened.st_mode))
        throw std::runtime_error("camera is not a character device");
    const auto node = fs::canonical(fs::path("/sys/dev/char") /
        (std::to_string(major(opened.st_rdev)) + ":" + std::to_string(minor(opened.st_rdev))));
    return identity_from_node(node, "/sys");
}

bool supports_grey(int fd) {
    v4l2_capability cap{};
    if (ioctl(fd, VIDIOC_QUERYCAP, &cap) != 0) return false;
    const auto flags = cap.capabilities & V4L2_CAP_DEVICE_CAPS ? cap.device_caps : cap.capabilities;
    if (!(flags & V4L2_CAP_STREAMING) || !(flags & V4L2_CAP_VIDEO_CAPTURE)) return false;
    v4l2_fmtdesc format{};
    format.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    for (format.index = 0; format.index < 256; ++format.index) {
        if (ioctl(fd, VIDIOC_ENUM_FMT, &format) != 0) return false;
        if (format.pixelformat == V4L2_PIX_FMT_GREY) return true;
    }
    return false;
}
}

void facelock::verify_camera_binding(int fd, const char* expected) {
    if (!expected || identity(fd) != expected)
        throw std::runtime_error("unconfirmed camera");
}

extern "C" int nf_probe_ir_device(const char* device, char* out, std::size_t capacity) {
    if (!device || !out || !capacity) return -1;
    out[0] = '\0';
    int fd = open(device, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOCTTY);
    if (fd < 0) return -1;
    int result = -1;
    try {
        const auto value = identity(fd);
        if (value.size() < capacity && supports_grey(fd)) {
            std::memcpy(out, value.c_str(), value.size() + 1);
            result = 0;
        }
    } catch (...) {} // Treat unavailable identity or format as unconfirmed.
    close(fd);
    return result;
}
