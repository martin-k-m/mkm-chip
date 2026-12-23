/* Copy 512 words and add them up, unrolled by four. */
static int from[512], to[512];
int main(void) {
    int sum = 0;
    for (int i = 0; i < 512; i++) from[i] = i ^ 0x55;
    for (int round = 0; round < 4; round++)
        for (int i = 0; i < 512; i += 4) {
            int a = from[i], b = from[i + 1], c = from[i + 2], d = from[i + 3];
            to[i] = a; to[i + 1] = b; to[i + 2] = c; to[i + 3] = d;
            sum += a + b + c + d;
        }
    return sum;
}
