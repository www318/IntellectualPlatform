#include "ipx_search.hpp"
#include <cmath>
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
