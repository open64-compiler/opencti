#include <stdio.h>

static int opencti_debug_marker(int observation)
{
    return observation + 1;
}

int main(void)
{
    printf("result=%d\n", opencti_debug_marker(6));
    return 0;
}
