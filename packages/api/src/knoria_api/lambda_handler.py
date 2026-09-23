"""AWS Lambda entry point. CloudFront forwards /api/* to the HTTP API unchanged."""

from mangum import Mangum

from knoria_api.app import create_app

handler = Mangum(create_app(), lifespan="off", api_gateway_base_path="/api")
