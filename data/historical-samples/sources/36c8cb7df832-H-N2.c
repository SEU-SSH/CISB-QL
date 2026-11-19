int fetch(int *arg, int *replacement) {
  int saved = *arg;
  arg = replacement;
  if (arg) return saved;
  return 0;
}
