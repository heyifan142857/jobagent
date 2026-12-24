from ..rate_limit import create_limiter

# Rate limiter for /api/* routes. Each endpoint must include ``request: Request``
# in its signature for slowapi to extract the client IP.
api_limiter = create_limiter()
