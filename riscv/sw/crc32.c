/* CRC-32 of 256 bytes, one bit at a time: shifts, xors and short branches. */
int main(void) {
    unsigned crc = 0xffffffffu;
    for (unsigned i = 0; i < 256; i++) {
        crc ^= i;
        for (int bit = 0; bit < 8; bit++)
            crc = (crc & 1) ? (crc >> 1) ^ 0xedb88320u : crc >> 1;
    }
    return (int)~crc;
}
