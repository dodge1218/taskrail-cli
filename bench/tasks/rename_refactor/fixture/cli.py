from money import fmt_money
import sys


def main(argv):
    for a in argv:
        print(fmt_money(int(a)))


if __name__ == "__main__":
    main(sys.argv[1:])
