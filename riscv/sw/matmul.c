/* 8 x 8 matrix product. RV32I has no multiply, so mul() adds and shifts. */
static int a[8][8], b[8][8], c[8][8];
static __attribute__((noinline)) int mul(unsigned x, unsigned y) {
    unsigned sum = 0;
    for (; y; y >>= 1, x <<= 1)
        if (y & 1) sum += x;
    return (int)sum;
}
int main(void) {
    int check = 0;
    for (int i = 0; i < 8; i++)
        for (int j = 0; j < 8; j++) { a[i][j] = i + 2 * j + 1; b[i][j] = 3 * i + j + 2; }
    for (int i = 0; i < 8; i++)
        for (int j = 0; j < 8; j++) {
            int sum = 0;
            for (int k = 0; k < 8; k++) sum += mul((unsigned)a[i][k], (unsigned)b[k][j]);
            c[i][j] = sum;
            check = (check << 1) ^ sum;
        }
    return check;
}
