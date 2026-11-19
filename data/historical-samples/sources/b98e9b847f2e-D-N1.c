int probe(int k) {
  if (k < 0 || k >= 32) return -1;
  int result = 1 << k;
  return result == 0;
}
