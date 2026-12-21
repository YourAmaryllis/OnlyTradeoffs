"""Official offline evaluation target.

The public site is static and never calls a model. Official runs use one pinned
Grok model through the xAI API, three seeds, and are saved under runs/ before
the site is built.

grok-4.7 is the flagship id named by the xAI model docs (https://docs.x.ai/docs/models).
The repo itself did not previously pin a Grok model id.
"""

PROVIDER = "openai"  # OpenAI-compatible client
BASE_URL = "https://api.x.ai/v1"
KEY_ENV = "XAI_API_KEY"
MODEL = "grok-4.7"
RUNS = 3
SLUG = f"{PROVIDER}__{MODEL}"
