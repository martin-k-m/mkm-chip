/* Walk a linked list 20 times: two loads and a taken branch per step. The
   compiler puts other work behind each load, so the core never has to wait. */
struct node { struct node *next; int value; };
static struct node nodes[128];
int main(void) {
    int sum = 0;
    for (int i = 0; i < 128; i++) {
        nodes[i].next = &nodes[(i + 37) & 127];
        nodes[i].value = i;
    }
    for (int round = 0; round < 20; round++) {
        struct node *n = &nodes[round];
        do { sum += n->value; n = n->next; } while (n != &nodes[round]);
    }
    return sum; /* 20 * 8128 = 162560 */
}
