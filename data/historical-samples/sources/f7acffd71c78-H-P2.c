int inspect(unsigned count) {
  unsigned bits = 1U << count;
  unsigned saved = bits;
  return saved != 0;
}
