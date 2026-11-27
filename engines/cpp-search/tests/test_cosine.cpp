#include "ipx_search.hpp"
#include <array>
#include <cassert>
#include <cmath>

int main() {
    const std::array<float, 3> a{1, 0, 0}, b{1, 1, 0}, zero{0, 0, 0};
    assert(std::abs(ipx::cosine_similarity(a, b) - 0.70710678) < 1e-6);
    assert(ipx::cosine_similarity(a, zero) == 0);
}
