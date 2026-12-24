/* Code from 0x80000000, then data. The stack grows down from the top of 128 KiB. */
OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS
{
  . = 0x80000000;
  .text   : { *(.text.init) *(.text .text.*) }
  . = ALIGN(64);
  .tohost : { *(.tohost) }
  . = ALIGN(64);
  .data   : { *(.data .data.* .rodata .rodata.* .sdata .sdata.* .srodata .srodata.*) }
  .bss    : { *(.bss .bss.* .sbss .sbss.* COMMON) }
  _end = .;
  _stack_top = 0x80020000;
  _fault_port = tohost;
  _fault_code = 3;            /* the run ends as "case 1 failed" */
}
