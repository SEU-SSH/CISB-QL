int inspect(int count) {
  if (count >= 32) return -1;
  int bits = 1 << count;
  return bits == 0;
}
