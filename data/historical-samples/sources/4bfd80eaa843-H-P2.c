int fetch(int *arg) {
  int saved = arg[1];
  if (0 != arg) return saved;
  return 0;
}
