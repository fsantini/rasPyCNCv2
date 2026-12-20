import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def imagePath(name):
    return os.path.join(BASE_DIR, 'images', name)
