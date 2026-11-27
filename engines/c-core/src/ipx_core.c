#include "ipx_core.h"
#include <stdlib.h>
#include <string.h>

int ipx_buffer_init(ipx_buffer *buffer, size_t initial_capacity) {
    if (buffer == NULL) return -1;
    buffer->data = initial_capacity == 0 ? NULL : malloc(initial_capacity);
    if (initial_capacity != 0 && buffer->data == NULL) return -2;
    buffer->length = 0;
    buffer->capacity = initial_capacity;
    return 0;
}

int ipx_buffer_append(ipx_buffer *buffer, const uint8_t *data, size_t length) {
    if (buffer == NULL || (length != 0 && data == NULL)) return -1;
    if (length > SIZE_MAX - buffer->length) return -2;
    size_t required = buffer->length + length;
    if (required > buffer->capacity) {
        size_t capacity = buffer->capacity == 0 ? 64 : buffer->capacity;
        while (capacity < required) {
            if (capacity > SIZE_MAX / 2) { capacity = required; break; }
            capacity *= 2;
        }
        uint8_t *next = realloc(buffer->data, capacity);
        if (next == NULL) return -3;
        buffer->data = next;
        buffer->capacity = capacity;
    }
    if (length != 0) memcpy(buffer->data + buffer->length, data, length);
    buffer->length = required;
    return 0;
}

void ipx_buffer_free(ipx_buffer *buffer) {
    if (buffer == NULL) return;
    free(buffer->data);
    buffer->data = NULL;
    buffer->length = buffer->capacity = 0;
}
