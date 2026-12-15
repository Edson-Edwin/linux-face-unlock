#ifndef FACEFAST_ENGINE_H
#define FACEFAST_ENGINE_H
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
#define NF_MAX_FACES 16
#define NF_BLACK_FRAME 1u
#define NF_DARK_FRAME 2u
// Multiple faces: the count is available and every descriptor is cleared.
#define NF_AMBIGUOUS_FRAME 4u

typedef struct nf_face {
    int32_t left, top, right, bottom;
    int32_t landmarks[10];
    double descriptor[128];
} nf_face;
typedef struct nf_result {
    uint32_t face_count, flags;
    int32_t width, height;
    double darkness;
    nf_face faces[NF_MAX_FACES];
} nf_result;

// Each engine/camera belongs to one caller thread. Models are standard dlib
// serialized assets, not enrolled-user data. No function logs image/descriptors.
void *nf_engine_create(const char *hog_path, const char *landmarks_path,
                       const char *encoder_path);
void nf_engine_destroy(void *engine);
int nf_process_bgr(void *engine, const uint8_t *data, int width, int height,
                   size_t stride, double max_height, double dark_threshold,
                   nf_result *result);
// Contiguous or padded single-channel GREY frame, same path as V4L2 capture.
int nf_process_grey(void *engine, const uint8_t *data, int width, int height,
                    size_t stride, double max_height, double dark_threshold,
                    nf_result *result);
// Replay a GREY camera sequence. Initialize retry_in to 1 per stream and
// pass it back unchanged on each frame. Null selects single-frame parity.
int nf_process_grey_stream(void *engine, const uint8_t *data, int width, int height,
                           size_t stride, double max_height, double dark_threshold,
                           nf_result *result, uint32_t *retry_in);
// Parity-only seam; same preprocessing called by nf_process_bgr. Output arrays
// are caller-owned. No persistent copy is retained; capacities are in bytes.
int nf_preprocess_bgr(const uint8_t *data, int width, int height, size_t stride,
                      double max_height, double dark_threshold,
                      uint8_t *gray_out, size_t gray_capacity,
                      uint8_t *bgr_out, size_t bgr_capacity, nf_result *result);
// Direct V4L2 capture: GREY only, bounded mmap buffers. Width/height -1 retain
// current supported size; fps -1 selects highest enumerated discrete rate.
// Unsupported format/configuration fails, never silently changes recognition.
void *nf_camera_open(const char *device, int width, int height, int fps);
// Checks a supplied binding on the opened device before stream-on. The first
// process call discards the warmup backlog. A null binding selects compatibility mode.
void *nf_camera_start(const char *device, int width, int height, int fps, const char *binding);
void nf_camera_destroy(void *camera);
// Diagnostic durations in microseconds. Captures and discards without loading models.
typedef struct nf_camera_timings {
    uint64_t open_us, configure_us, stream_on_us, warmup_us, fresh_frame_us, close_us;
} nf_camera_timings;
int nf_camera_bench(const char *device, int width, int height, int fps, const char *binding,
                    nf_camera_timings *output);
int nf_camera_process(void *camera, void *engine, double max_height,
                      double dark_threshold, nf_result *result);
// Thread-local generic error text; never contains face data or model contents.
const char *nf_last_error(void);
unsigned int nf_abi_version(void);
#ifdef __cplusplus
}
#endif
#endif
