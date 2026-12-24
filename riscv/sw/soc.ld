/* For rtl/soc.v: 4 KiB of RAM, filled when the FPGA is configured. */
OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS
{
  . = 0x80000000;
  .text   : { *(.text.init) *(.text .text.*) }
  .tohost : { *(.tohost) }
  .data   : { *(.data .data.* .rodata .rodata.* .sdata .sdata.* .srodata .srodata.*) }
  .bss    : { *(.bss .bss.* .sbss .sbss.* COMMON) }
  _end = .;
  _stack_top = 0x80001000;
  _fault_port = 0x10000008;   /* the LEDs */
  _fault_code = 2;            /* red */
  ASSERT(_end <= 0x80000e00, "no room left for the stack")
}
