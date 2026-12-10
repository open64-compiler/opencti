#include <stdio.h>

static int classify(int value)
{
    return value & 1 ? value + 1 : value + 2;
}

int main(void)
{
    int total = 0;
    for (int n = 0; n < 5; ++n)
        total += classify(n);
    printf("total=%d\n", total);
    return 0;
}
