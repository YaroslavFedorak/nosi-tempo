# запуск бота: python main.py — те саме, що python -m nosi_tempo
import sys

from nosi_tempo.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
