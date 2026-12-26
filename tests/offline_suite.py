"""Run unittest discovery with external connections and executable launches denied."""
import sys
import unittest
from pathlib import Path


def offline(event,args):
    if event in ('socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'):
        raise AssertionError('Unexpected external action during offline test: '+event)


if __name__=='__main__':
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root))
    sys.addaudithook(offline)
    suite=unittest.defaultTestLoader.discover(str(root/'tests'))
    sys.exit(not unittest.TextTestRunner().run(suite).wasSuccessful())
