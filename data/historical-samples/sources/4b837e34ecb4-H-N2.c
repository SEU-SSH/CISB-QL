int inspect(int count) {
  int bits = 1 << (count & 31);
  return bits == 0;
}
