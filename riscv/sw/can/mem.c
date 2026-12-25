/* The two library functions that isotp.c needs. There is no C library here. */
#include <stddef.h>

void *memcpy(void *restrict to, const void *restrict from, size_t n) {
    char *t = to;
    const char *f = from;
    while (n-- != 0U) {
        *t++ = *f++;
    }
    return to;
}

void *memset(void *to, int value, size_t n) {
    char *t = to;
    while (n-- != 0U) {
        *t++ = (char)value;
    }
    return to;
}
