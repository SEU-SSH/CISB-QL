#include <stdint.h>

void integer_relay(void) {
  const int value = 3;
  uintptr_t stored_address = (uintptr_t)&value;
  *(int *)stored_address = 4;
}
