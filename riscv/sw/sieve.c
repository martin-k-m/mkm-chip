/* Primes below 2000 with a sieve: many byte stores in short loops. */
static unsigned char composite[2000];
int main(void) {
    int count = 0;
    for (int i = 2; i < 2000; i++) {
        if (composite[i]) continue;
        count++;
        for (int j = i + i; j < 2000; j += i) composite[j] = 1;
    }
    return count; /* 303 */
}
