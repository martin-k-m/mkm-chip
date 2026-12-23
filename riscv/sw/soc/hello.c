/* Runs on rtl/soc.v. Prints a few lines over the serial port, then sends back
 * every byte it receives, letters in upper case. */
#define UART_DATA  (*(volatile unsigned *)0x10000000)
#define UART_STATE (*(volatile unsigned *)0x10000004)
#define LEDS       (*(volatile unsigned *)0x10000008)
#define RECEIVED   2u
#define LOST       4u
#define BAD_STOP   8u

static void put(char c) { UART_DATA = (unsigned char)c; }   /* waits by itself */

static void print(const char *s) {
    while (*s) put(*s++);
}

static void print_number(unsigned n) {
    static const unsigned tens[] = {1000, 100, 10, 1};
    int started = 0;
    for (int i = 0; i < 4; i++) {
        char digit = '0';
        while (n >= tens[i]) { n -= tens[i]; digit++; }
        if (digit != '0' || started || i == 3) { put(digit); started = 1; }
    }
}

static unsigned char composite[60];

int main(void) {
    /* The reset button does not fill the RAM again, so clear the table here. */
    for (unsigned n = 0; n < sizeof composite; n++) composite[n] = 0;
    print("Hello from RV32I\nprimes:");
    for (unsigned n = 2; n < sizeof composite; n++) {
        if (composite[n]) continue;
        put(' ');
        print_number(n);
        for (unsigned m = n + n; m < sizeof composite; m += n) composite[m] = 1;
    }
    print("\n> ");
    LEDS = 1;
    for (;;) {
        unsigned state = UART_STATE;
        if (state & LOST) put('!');
        if (state & BAD_STOP) put('?');
        if (!(state & RECEIVED)) continue;
        char c = (char)UART_DATA;
        put(c >= 'a' && c <= 'z' ? c - 32 : c);
    }
}
