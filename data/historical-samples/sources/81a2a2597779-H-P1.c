int fetch(int *arg) {
  int *copy = arg;
  int saved = *copy;
  if (copy == 0) return -1;
  return saved;
}
