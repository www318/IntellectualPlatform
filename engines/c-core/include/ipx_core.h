#ifndef IPX_CORE_H
#define IPX_CORE_H
#include <stddef.h>
#include <stdint.h>

typedef struct { uint8_t *data; size_t length; size_t capacity; } ipx_buffer;
int ipx_buffer_init(ipx_buffer *buffer, size_t initial_capacity);
int ipx_buffer_append(ipx_buffer *buffer, const uint8_t *data, size_t length);
void ipx_buffer_free(ipx_buffer *buffer);
#endif
