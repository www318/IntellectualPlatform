#include "ipx_core.h"
#include <assert.h>
#include <string.h>

int main(void) {
    ipx_buffer buffer;
    assert(ipx_buffer_init(&buffer, 1) == 0);
    const uint8_t first[] = "IPX";
    assert(ipx_buffer_append(&buffer, first, sizeof(first) - 1) == 0);
    assert(buffer.length == 3 && memcmp(buffer.data, "IPX", 3) == 0);
    ipx_buffer_free(&buffer);
    assert(buffer.data == NULL && buffer.length == 0);
    return 0;
}
