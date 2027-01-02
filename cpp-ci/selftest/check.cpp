// Exit 0 when hxci_sum(n) matches the loop result for the n given on the command line
#include <cstdlib>

int hxci_sum(int n);

int main(int argc, char** argv) {
    const int n = argc > 1 ? std::atoi(argv[1]) : 0;
    int expect = 0;
    for (int i = 1; i <= n; ++i) {
        expect += i;
    }
    return hxci_sum(n) == expect ? 0 : 1;
}
