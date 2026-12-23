"""Flask extensions with no setup of their own, so any module can import them."""

from flask_caching import Cache

cache = Cache()
