{ unstablePkgs, ... }:
unstablePkgs.caddy.withPlugins {
  plugins = [
    "github.com/caddy-dns/cloudflare@v0.2.2"
    "github.com/mholt/caddy-ratelimit@v0.1.0"
  ];
  hash = "sha256-9SWTI/ZQmDTIPlS1/KAv4cJ1sgo/W9GK9rPoFP1RKFk=";
}
