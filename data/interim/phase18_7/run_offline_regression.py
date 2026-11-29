"""Extend the unchanged Phase18.6 network-guarded regression selection."""
import runpy
import pytest
original=pytest.main
def main(args):return original(['tests/test_phase18_7.py',*args])
pytest.main=main
runpy.run_path('data/interim/phase18_6/run_offline_regression.py',run_name='__main__')
