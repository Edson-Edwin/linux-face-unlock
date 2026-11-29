#include <dlib/image_processing/frontal_face_detector.h>
#include <dlib/serialize.h>
#include <iostream>

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    try {
        dlib::serialize(argv[1]) << dlib::get_frontal_face_detector();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
