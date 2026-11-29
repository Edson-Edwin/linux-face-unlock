// Network type adapted from dlib, Copyright (C) 2017 Davis E. King. See LICENSE.
#include "engine.h"
#include <dlib/dnn.h>
#include <dlib/image_processing/frontal_face_detector.h>
#include <dlib/image_processing/shape_predictor.h>
#include <dlib/image_transforms.h>
#include <dlib/opencv/cv_image.h>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <linux/videodev2.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <poll.h>
#include <fcntl.h>
#include <unistd.h>
#include <cerrno>
#include <cmath>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <vector>
#include <string>

namespace {
thread_local std::string last_error;
std::once_flag opencv_configured;
void configure_opencv() {
    std::call_once(opencv_configured, [] { cv::setNumThreads(1); });
}
// Network definition follows dlib20.0.1 tools/python/src/face_recognition.cpp.
using namespace dlib;
template <template <int,template<typename>class,int,typename> class block, int N, template<typename>class BN, typename SUBNET>
using residual = add_prev1<block<N,BN,1,tag1<SUBNET>>>;
template <template <int,template<typename>class,int,typename> class block, int N, template<typename>class BN, typename SUBNET>
using residual_down = add_prev2<avg_pool<2,2,2,2,skip1<tag2<block<N,BN,2,tag1<SUBNET>>>>>>;
template <int N, template <typename> class BN, int stride, typename SUBNET>
using block = BN<con<N,3,3,1,1,relu<BN<con<N,3,3,stride,stride,SUBNET>>>>>;
template <int N, typename SUBNET> using ares = relu<residual<block,N,affine,SUBNET>>;
template <int N, typename SUBNET> using ares_down = relu<residual_down<block,N,affine,SUBNET>>;
template <typename SUBNET> using alevel0 = ares_down<256,SUBNET>;
template <typename SUBNET> using alevel1 = ares<256,ares<256,ares_down<256,SUBNET>>>;
template <typename SUBNET> using alevel2 = ares<128,ares<128,ares_down<128,SUBNET>>>;
template <typename SUBNET> using alevel3 = ares<64,ares<64,ares<64,ares_down<64,SUBNET>>>>;
template <typename SUBNET> using alevel4 = ares<32,ares<32,ares<32,SUBNET>>>;
using anet_type = loss_metric<fc_no_bias<128,avg_pool_everything<alevel0<alevel1<alevel2<alevel3<alevel4<max_pool<3,3,2,2,relu<affine<con<32,7,7,2,2,input_rgb_image_sized<150>>>>>>>>>>>>>;

struct Engine {
    frontal_face_detector detector;
    shape_predictor predictor;
    anet_type encoder;
    Engine(const char *hog, const char *landmarks, const char *net) {
        configure_opencv();
        deserialize(hog) >> detector;
        deserialize(landmarks) >> predictor;
        deserialize(net) >> encoder;
    }
};

void prepare(const cv::Mat& input, double max_height, double dark_threshold,
             cv::Mat& frame, cv::Mat& gray, nf_result& result) {
    if (input.empty() || input.type() != CV_8UC3 || input.cols > 4096 || input.rows > 4096
        || !std::isfinite(max_height) || max_height < 32 || max_height > 2048
        || !std::isfinite(dark_threshold) || dark_threshold < 0 || dark_threshold > 100)
        throw std::runtime_error("invalid frame or preprocessing settings");
    std::memset(&result, 0, sizeof(result));
    frame = input;
    cv::cvtColor(input, gray, cv::COLOR_BGR2GRAY);
    auto clahe = cv::createCLAHE(2.0, cv::Size(8, 8));
    clahe->apply(gray, gray);
    const int channels[] = {0}, bins[] = {8};
    const float range[] = {0, 256};
    const float* ranges[] = {range};
    cv::Mat histogram;
    cv::calcHist(&gray, 1, channels, cv::Mat(), histogram, 1, bins, ranges);
    // numpy sums the eight float32 histogram bins; all counts here are exact.
    float total = 0;
    for (int i = 0; i < 8; ++i) total += histogram.at<float>(i);
    // Preserve NumPy float32 division and multiplication before conversion.
    result.darkness = total == 0 ? 100.0 : static_cast<double>(histogram.at<float>(0) / total * 100.0f);
    result.width = input.cols; result.height = input.rows;
    if (total == 0 || result.darkness == 100.0) { result.flags = NF_BLACK_FRAME; return; }
    if (result.darkness > dark_threshold) { result.flags = NF_DARK_FRAME; return; }
    const double scale = max_height / input.rows;
    if (scale != 1.0) {
        if (input.cols * scale > 8192 || input.cols * scale * max_height > 16777216)
            throw std::runtime_error("scaled frame exceeds resource bounds");
        cv::resize(input, frame, cv::Size(), scale, scale, cv::INTER_AREA);
        cv::resize(gray, gray, cv::Size(), scale, scale, cv::INTER_AREA);
    } else { frame = input; }
    result.width = frame.cols; result.height = frame.rows;
}

void process(Engine& engine, const cv::Mat& input, double max_height,
             double dark_threshold, nf_result& result) {
    cv::Mat frame, gray;
    prepare(input, max_height, dark_threshold, frame, gray, result);
    if (result.flags) return;
    // Exact grayscale upscale branch from dlib's Python detector wrapper.
    pyramid_down<2> pyramid;
    array2d<unsigned char> upsampled;
    cv_image<unsigned char> gray_view(gray);
    pyramid_up(gray_view, upsampled, pyramid);
    std::vector<rect_detection> detections;
    engine.detector(upsampled, detections, 0.0);
    if (detections.size() > NF_MAX_FACES)
        throw std::runtime_error("face count exceeds resource bound");
    cv_image<rgb_pixel> rgb_view(frame);
    // Intentionally interpret BGR storage as RGB like current Howdy/dlib Python.
    // GREY IR frames have identical channels. Reordering would change RGB-camera
    // enrolment behaviour, so do not silently correct it here.
    for (size_t i = 0; i < detections.size(); ++i) {
        const dlib::rectangle box = pyramid.rect_down(detections[i].rect, 1);
        const auto shape = engine.predictor(rgb_view, box);
        if (shape.num_parts() != 5) throw std::runtime_error("unexpected landmark model");
        dlib::array<matrix<rgb_pixel>> chips;
        std::vector<chip_details> details{get_face_chip_details(shape, 150, 0.25)};
        extract_image_chips(rgb_view, details, chips);
        const auto descriptors = engine.encoder(chips, 16);
        if (descriptors.size() != 1 || descriptors[0].size() != 128)
            throw std::runtime_error("invalid descriptor result");
        auto& out = result.faces[i];
        out.left = box.left(); out.top = box.top();
        out.right = box.right(); out.bottom = box.bottom();
        for (int n = 0; n < 5; ++n) {
            out.landmarks[n*2] = shape.part(n).x();
            out.landmarks[n*2+1] = shape.part(n).y();
        }
        for (int n = 0; n < 128; ++n) {
            out.descriptor[n] = static_cast<double>(descriptors[0](n));
            if (!std::isfinite(out.descriptor[n])) throw std::runtime_error("non-finite descriptor");
        }
    }
    result.face_count = static_cast<uint32_t>(detections.size());
}

int control(int fd, unsigned long request, void *arg) {
    int result;
    do { result = ioctl(fd, request, arg); } while (result < 0 && errno == EINTR);
    return result;
}
struct Mapping { void* data = MAP_FAILED; size_t size = 0; };
struct Camera {
    int fd = -1;
    bool streaming = false;
    uint32_t width = 0, height = 0, stride = 0;
    std::vector<Mapping> buffers;
    cv::Mat bgr;
    ~Camera() {
        if (streaming) { auto type = V4L2_BUF_TYPE_VIDEO_CAPTURE; control(fd, VIDIOC_STREAMOFF, &type); }
        for (const auto& b : buffers) if (b.data != MAP_FAILED) munmap(b.data, b.size);
        if (fd >= 0) close(fd);
    }
    void initialize(const char *path, int requested_width, int requested_height, int fps) {
        fd = open(path, O_RDWR | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) throw std::runtime_error("cannot open capture device");
        v4l2_capability capability{};
        if (control(fd, VIDIOC_QUERYCAP, &capability) < 0) throw std::runtime_error("cannot query capture capabilities");
        const auto caps = capability.capabilities & V4L2_CAP_DEVICE_CAPS ? capability.device_caps : capability.capabilities;
        if (!(caps & V4L2_CAP_VIDEO_CAPTURE) || !(caps & V4L2_CAP_STREAMING))
            throw std::runtime_error("unsupported capture device");
        v4l2_format format{}; format.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
        if (control(fd, VIDIOC_G_FMT, &format) < 0) throw std::runtime_error("cannot query capture format");
        if (requested_width != -1) format.fmt.pix.width = requested_width;
        if (requested_height != -1) format.fmt.pix.height = requested_height;
        format.fmt.pix.pixelformat = V4L2_PIX_FMT_GREY;
        if (control(fd, VIDIOC_S_FMT, &format) < 0 || format.fmt.pix.pixelformat != V4L2_PIX_FMT_GREY)
            throw std::runtime_error("camera does not provide GREY capture");
        width = format.fmt.pix.width; height = format.fmt.pix.height;
        stride = format.fmt.pix.bytesperline;
        if (!width || !height || width > 4096 || height > 4096 || stride < width || stride > 65536
            || static_cast<uint64_t>(stride) * height > 16777216)
            throw std::runtime_error("invalid capture dimensions");
        if ((requested_width > 0 && width != static_cast<uint32_t>(requested_width))
            || (requested_height > 0 && height != static_cast<uint32_t>(requested_height)))
            throw std::runtime_error("requested capture dimensions unsupported");
        if (fps != 0) {
            v4l2_streamparm parameter{}; parameter.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
            if (control(fd, VIDIOC_G_PARM, &parameter) < 0) throw std::runtime_error("cannot query capture rate");
            v4l2_fract interval{1, static_cast<uint32_t>(fps > 0 ? fps : 30)};
            if (fps == -1) {
                bool found = false;
                v4l2_frmivalenum rate{}; rate.pixel_format = V4L2_PIX_FMT_GREY;
                rate.width = width; rate.height = height;
                for (rate.index = 0; rate.index < 128 && control(fd, VIDIOC_ENUM_FRAMEINTERVALS, &rate) == 0; ++rate.index) {
                    if (rate.type != V4L2_FRMIVAL_TYPE_DISCRETE || !rate.discrete.numerator || !rate.discrete.denominator)
                        throw std::runtime_error("unsupported capture rate enumeration");
                    if (!found || static_cast<uint64_t>(rate.discrete.numerator) * interval.denominator
                            < static_cast<uint64_t>(interval.numerator) * rate.discrete.denominator) {
                        interval = rate.discrete; found = true;
                    }
                }
                if (!found) throw std::runtime_error("capture rates unavailable");
            }
            parameter.parm.capture.timeperframe = interval;
            if (control(fd, VIDIOC_S_PARM, &parameter) < 0) throw std::runtime_error("cannot set capture rate");
            const auto actual = parameter.parm.capture.timeperframe;
            if (!actual.numerator || !actual.denominator
                || static_cast<uint64_t>(actual.numerator) * interval.denominator
                    != static_cast<uint64_t>(interval.numerator) * actual.denominator)
                throw std::runtime_error("requested capture rate unsupported");
        }
        v4l2_requestbuffers request{}; request.count = 4;
        request.type = V4L2_BUF_TYPE_VIDEO_CAPTURE; request.memory = V4L2_MEMORY_MMAP;
        if (control(fd, VIDIOC_REQBUFS, &request) < 0 || request.count < 2 || request.count > 4)
            throw std::runtime_error("cannot allocate bounded capture buffers");
        buffers.resize(request.count);
        for (uint32_t i = 0; i < request.count; ++i) {
            v4l2_buffer buffer{}; buffer.type = request.type; buffer.memory = request.memory; buffer.index = i;
            if (control(fd, VIDIOC_QUERYBUF, &buffer) < 0 || buffer.length < static_cast<uint64_t>(stride) * height || buffer.length > 16777216)
                throw std::runtime_error("invalid capture buffer");
            buffers[i].size = buffer.length;
            buffers[i].data = mmap(nullptr, buffer.length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, buffer.m.offset);
            if (buffers[i].data == MAP_FAILED || control(fd, VIDIOC_QBUF, &buffer) < 0)
                throw std::runtime_error("cannot map capture buffer");
        }
        auto type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
        if (control(fd, VIDIOC_STREAMON, &type) < 0) throw std::runtime_error("cannot start capture");
        streaming = true;
        read(); // Match Howdy's initial VideoCapture.grab() warmup/discard.
    }
    void read() {
        pollfd descriptor{fd, POLLIN, 0};
        int poll_result;
        do { poll_result = poll(&descriptor, 1, 1500); } while (poll_result < 0 && errno == EINTR);
        if (poll_result <= 0 || !(descriptor.revents & POLLIN)) throw std::runtime_error("capture timed out");
        v4l2_buffer buffer{}; buffer.type = V4L2_BUF_TYPE_VIDEO_CAPTURE; buffer.memory = V4L2_MEMORY_MMAP;
        if (control(fd, VIDIOC_DQBUF, &buffer) < 0 || buffer.index >= buffers.size())
            throw std::runtime_error("cannot dequeue capture buffer");
        if (buffer.flags & V4L2_BUF_FLAG_ERROR || buffer.bytesused < static_cast<uint64_t>(stride) * height || buffer.bytesused > buffers[buffer.index].size) {
            control(fd, VIDIOC_QBUF, &buffer);
            throw std::runtime_error("invalid captured frame");
        }
        cv::Mat gray(height, width, CV_8UC1, buffers[buffer.index].data, stride);
        cv::cvtColor(gray, bgr, cv::COLOR_GRAY2BGR);
        if (control(fd, VIDIOC_QBUF, &buffer) < 0) throw std::runtime_error("cannot release capture buffer");
    }
};
void set_error(const char *message) { last_error = message; }
}

extern "C" unsigned int nf_abi_version(void) { return 1; }
extern "C" const char *nf_last_error(void) { return last_error.c_str(); }
extern "C" void *nf_engine_create(const char *hog, const char *landmarks, const char *encoder) {
    last_error.clear();
    try {
        if (!hog || !landmarks || !encoder) throw std::runtime_error("missing model path");
        return new Engine(hog, landmarks, encoder);
    } catch (const std::exception&) { set_error("recognition model initialization failed"); }
      catch (...) { set_error("recognition model initialization failed"); }
    return nullptr;
}
extern "C" void nf_engine_destroy(void *engine) { delete static_cast<Engine*>(engine); }
extern "C" int nf_process_bgr(void *engine, const uint8_t *data, int width, int height,
                              size_t stride, double max_height, double dark_threshold, nf_result *result) {
    last_error.clear();
    if (result) std::memset(result, 0, sizeof(*result));
    try {
        if (!engine || !data || !result || width <= 0 || height <= 0 || width > 4096 || height > 4096
            || stride < static_cast<size_t>(width) * 3 || stride > 65536)
            throw std::runtime_error("invalid frame arguments");
        cv::Mat view(height, width, CV_8UC3, const_cast<uint8_t*>(data), stride);
        process(*static_cast<Engine*>(engine), view, max_height, dark_threshold, *result);
        return 0;
    } catch (const std::exception& e) { set_error(e.what()); }
      catch (...) { set_error("frame processing failed"); }
    if (result) std::memset(result, 0, sizeof(*result));
    return -1;
}
extern "C" void *nf_camera_open(const char *device, int width, int height, int fps) {
    last_error.clear();
    try {
        if (!device || !*device || (width != -1 && (width <= 0 || width > 4096))
            || (height != -1 && (height <= 0 || height > 4096)) || fps < -1 || fps > 120)
            throw std::runtime_error("invalid capture settings");
        configure_opencv();
        auto camera = std::make_unique<Camera>();
        camera->initialize(device, width, height, fps);
        return camera.release();
    } catch (const std::exception& e) { set_error(e.what()); }
      catch (...) { set_error("capture initialization failed"); }
    return nullptr;
}
extern "C" void nf_camera_destroy(void *camera) { delete static_cast<Camera*>(camera); }
extern "C" int nf_camera_process(void *camera, void *engine, double max_height,
                                 double dark_threshold, nf_result *result) {
    last_error.clear();
    if (result) std::memset(result, 0, sizeof(*result));
    try {
        if (!camera || !engine || !result) throw std::runtime_error("missing capture or engine");
        auto& capture = *static_cast<Camera*>(camera);
        capture.read();
        process(*static_cast<Engine*>(engine), capture.bgr, max_height, dark_threshold, *result);
        return 0;
    } catch (const std::exception& e) { set_error(e.what()); }
      catch (...) { set_error("capture processing failed"); }
    if (result) std::memset(result, 0, sizeof(*result));
    return -1;
}

extern "C" int nf_preprocess_bgr(const uint8_t *data, int width, int height, size_t stride,
                                 double max_height, double dark_threshold,
                                 uint8_t *gray_out, size_t gray_capacity,
                                 uint8_t *bgr_out, size_t bgr_capacity, nf_result *result) {
    last_error.clear();
    if (result) std::memset(result, 0, sizeof(*result));
    try {
        if (!data || !result || !gray_out || !bgr_out || width <= 0 || height <= 0
            || width > 4096 || height > 4096 || stride < static_cast<size_t>(width)*3 || stride > 65536)
            throw std::runtime_error("invalid preprocessing arguments");
        configure_opencv();
        cv::Mat view(height, width, CV_8UC3, const_cast<uint8_t*>(data), stride), frame, gray;
        prepare(view, max_height, dark_threshold, frame, gray, *result);
        if (gray.total() > gray_capacity || frame.total()*3 > bgr_capacity)
            throw std::runtime_error("preprocessing output buffer too small");
        for (int row = 0; row < gray.rows; ++row)
            std::memcpy(gray_out + static_cast<size_t>(row)*gray.cols, gray.ptr(row), gray.cols);
        for (int row = 0; row < frame.rows; ++row)
            std::memcpy(bgr_out + static_cast<size_t>(row)*frame.cols*3, frame.ptr(row), static_cast<size_t>(frame.cols)*3);
        return 0;
    } catch (const std::exception& e) { set_error(e.what()); }
      catch (...) { set_error("preprocessing failed"); }
    if (result) std::memset(result, 0, sizeof(*result));
    return -1;
}
