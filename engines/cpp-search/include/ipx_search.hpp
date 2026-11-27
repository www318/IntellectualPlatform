#ifndef IPX_SEARCH_HPP
#define IPX_SEARCH_HPP
#include <span>

namespace ipx {
double cosine_similarity(std::span<const float> left, std::span<const float> right);
}
#endif
