/* Bubble sort of 64 pseudo-random numbers: loads, compares, hard branches. */
static int a[64];
int main(void) {
    unsigned x = 12345;
    for (int i = 0; i < 64; i++) {
        x ^= x << 13; x ^= x >> 17; x ^= x << 5;
        a[i] = (int)x;
    }
    for (int n = 63; n > 0; n--)
        for (int i = 0; i < n; i++)
            if (a[i] > a[i + 1]) { int t = a[i]; a[i] = a[i + 1]; a[i + 1] = t; }
    for (int i = 0; i < 63; i++)
        if (a[i] > a[i + 1]) return 0;
    return a[0] ^ a[31] ^ a[63];
}
