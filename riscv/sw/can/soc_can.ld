/* For fpga/soc_can.v. The first two parts are filled when the FPGA is configured: 8 KiB that only
 * the instruction port reads, and 1 KiB for constants. The 48 KiB behind them start with anything in
 * them. crt0.S does not clear .bss: the program does. */
OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS
{
  . = 0x80000000;
  .text   : { *(.text.init) *(.text .text.*) }
  ASSERT(. <= 0x80002000, "the program does not fit in 8 KiB")
  . = 0x80002000;
  .rodata : { *(.rodata .rodata.* .srodata .srodata.*) }
  .tohost : { *(.tohost) }
  /* The reset button does not bring these back, so C code must not have any. crt0.S has one word. */
  .data   : { *(.data .data.* .sdata .sdata.*) }
  _end = .;
  ASSERT(_end <= 0x80002400, "the constants do not fit in 1 KiB")
  ASSERT(SIZEOF(.data) <= 4, "a variable with a start value")
  . = 0x80004000;
  .bss (NOLOAD) : { _bss = .; *(.bss .bss.* .sbss .sbss.* COMMON) . = ALIGN(4); _bss_end = .; }
  ASSERT(_bss_end <= 0x8000f000, "no room left for the stack")
  _stack_top = 0x80010000;
  _fault_port = 0x10000008;   /* the LEDs */
  _fault_code = 2;            /* red */
}
