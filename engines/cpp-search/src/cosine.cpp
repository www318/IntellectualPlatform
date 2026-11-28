#include "ipx_search.hpp"
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace ipx {
double cosine_similarity(std::span<const float> left, std::span<const float> right) {
    if (left.size() != right.size()) throw std::invalid_argument("vector dimensions differ");
    double dot = 0, left_norm = 0, right_norm = 0;
    for (std::size_t i = 0; i < left.size(); ++i) {
        dot += static_cast<double>(left[i]) * right[i];
        left_norm += static_cast<double>(left[i]) * left[i];
        right_norm += static_cast<double>(right[i]) * right[i];
    }
    if (left_norm == 0 || right_norm == 0) return 0;
    return dot / (std::sqrt(left_norm) * std::sqrt(right_norm));
}
}

// C ABI used by services/api/native.py through ctypes. The C++ core throws on
// misuse, so the boundary converts every failure into a neutral 0.0 score
// instead of unwinding through the Python frame.
#if defined(_WIN32)
#define IPX_EXPORT __declspec(dllexport)
#else
#define IPX_EXPORT __attribute__((visibility("default")))
#endif

extern "C" IPX_EXPORT double ipx_cosine_similarity(const float *left, const float *right, std::size_t length) {
    if (left == nullptr || right == nullptr || length == 0) return 0.0;
    try {
        return ipx::cosine_similarity(
            std::span<const float>(left, length),
            std::span<const float>(right, length));
    } catch (...) {
        return 0.0;
    }
}
