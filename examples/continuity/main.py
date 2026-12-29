"""Fixture for static analysis. No FastAPI installation is required to map this directory."""
from argparse import ArgumentParser
from fastapi import FastAPI
from pkg import pages, data

app = FastAPI()
app.include_router(pages.router)
app.include_router(data.router)

def main():
    parser = ArgumentParser()
    parser.add_argument("mode", choices=["api", "check"], default="check", nargs="?")
    return parser.parse_args().mode

if __name__ == "__main__":
    main()
