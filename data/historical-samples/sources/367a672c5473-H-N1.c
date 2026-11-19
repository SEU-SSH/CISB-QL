int fetch(int *arg) {
  unsigned long width = sizeof(*arg);
  if (arg) return (int)width;
  return 0;
}
