int inspect(unsigned count) {
  if (count >= 32) return -1;
  unsigned bits = 1U << count;
  return bits == 0;
}
