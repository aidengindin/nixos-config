{
  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-26.05";
    unstable.url = "github:nixos/nixpkgs/nixos-unstable";

    # managing user environments - both stable & unstable modules
    home-manager = {
      url = "github:nix-community/home-manager/release-26.05";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    hm-unstable = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "unstable";
    };

    # declarative Neovim (release matched to nixpkgs 26.05)
    nixvim = {
      url = "github:nix-community/nixvim/nixos-26.05";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    colmena.url = "github:zhaofengli/colmena";

    disko = {
      url = "github:nix-community/disko/latest";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    impermanence.url = "github:nix-community/impermanence";

    nixos-hardware.url = "github:nixos/nixos-hardware/master";

    # secrets management
    agenix = {
      url = "github:ryantm/agenix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    liftosaur-sync = {
      url = "github:aidengindin/liftosaur-sync";
      inputs.nixpkgs.follows = "unstable";
    };

    mcp-servers-nix = {
      url = "github:natsukium/mcp-servers-nix";
    };

    # Third-party sources for packages/. Inputs rather than fetchFromGitHub so
    # each is locked in flake.lock and moves only through the updater's 7-day
    # cooldown. Reached as self.inputs.* (see packageSources below).
    catppuccin-userstyles = {
      url = "github:catppuccin/userstyles";
      flake = false;
    };
    intervals-mcp-server = {
      url = "github:mvilanova/intervals-mcp-server";
      flake = false;
    };

    # Pin Hermes to a tagged release: its upstream Nix support is Tier 2 and
    # main may break between releases.
    hermes-agent.url = "github:NousResearch/hermes-agent/v2026.9.24";

    anduin = {
      url = "github:aidengindin/anduin";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # Third-party DankMaterialShell plugins (QML/JS run inside the desktop
    # shell). Inputs rather than fetchFromGitHub so each is locked in
    # flake.lock and moves only through the updater's 7-day cooldown.
    dms-plugins-avenge = {
      url = "github:AvengeMedia/dms-plugins";
      flake = false;
    };
    dms-plugins-nderscore = {
      url = "github:nderscore/dms-plugins";
      flake = false;
    };
    dms-plugin-emoji-launcher = {
      url = "github:devnullvoid/dms-emoji-launcher";
      flake = false;
    };
    dms-plugin-calculator = {
      url = "github:rochacbruno/DankCalculator";
      flake = false;
    };
    dms-plugin-nix-package-runner = {
      url = "github:iahccc/NixPackageRunner";
      flake = false;
    };
    dms-plugin-amd-gpu-monitor = {
      url = "github:JDKamalakar/DMS-AMD_GPU_Monitor_Revive";
      flake = false;
    };
    dms-plugin-ambient-sound = {
      url = "github:hthienloc/dms-ambient-sound";
      flake = false;
    };
    # Theme registry; only the catppuccin theme is used.
    dux-plugin-registry = {
      url = "github:duxlabs-dev/dux-plugin-registry";
      flake = false;
    };

    # Private Forgejo repositories are fetched over HTTPS: the CI guest may only
    # reach Forgejo on 443 and authenticates with the bot token, while personal
    # machines rewrite this to ssh://git@git.gindin.xyz:2222/ (see common/git.nix).
    job-scraper = {
      url = "git+https://git.gindin.xyz/aidengindin/job-scraper.git";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Canon's printer driver, kept privately so the print server still builds
    # if Canon withdraws the download. Its license forbids redistribution, so
    # it cannot live in this public repository.
    canon-ufriilt-driver = {
      url = "git+https://git.gindin.xyz/aidengindin/canon-ufriilt-driver.git";
      flake = false;
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      unstable,
      home-manager,
      hm-unstable,
      colmena,
      disko,
      impermanence,
      nixos-hardware,
      agenix,
      liftosaur-sync,
      mcp-servers-nix,
      hermes-agent,
      anduin,
      job-scraper,
      nixvim,
      ...
    }@inputs:
    let
      inherit (nixpkgs.lib) mapAttrs;

      pkgsConfig = {
        system = "x86_64-linux";
        config = {
          allowUnfree = true;
          # bitwarden-desktop pins electron 39, which 26.05 marks insecure.
          permittedInsecurePackages = [ "electron-39.8.10" ];
        };
      };

      # pre-configured pkgs instances
      stablePkgs = import nixpkgs pkgsConfig;
      unstablePkgs = import unstable pkgsConfig;

      # `flake = false` sources consumed by packages/.
      packageSources = {
        catppuccin-userstyles = self.inputs.catppuccin-userstyles;
        intervals-mcp-server = self.inputs.intervals-mcp-server;
      };

      # Standard modules shared by all NixOS systems,
      # with some conditional logic based on whether it tracks stable or unstable.
      # Note that not all modules are used by all systems,
      # but since their options are included in shared modules, they must be imported here.
      standardNixosModules = isUnstable: [
        (
          if isUnstable then hm-unstable.nixosModules.home-manager else home-manager.nixosModules.home-manager
        )
        agenix.nixosModules.default
        impermanence.nixosModules.impermanence
        disko.nixosModules.disko
        liftosaur-sync.nixosModules.default
      ];

      # special args for all NixOS systems
      standardSpecialArgs = {
        inherit
          agenix
          colmena
          unstablePkgs
          nixvim
          ;
        hermesAgent = hermes-agent;
        mcpServersNix = mcp-servers-nix;
        # Every host's evaluated config, for modules that describe the fleet
        # (blocky serves DNS for the Caddy domains of all hosts). Lazy, so a
        # host only evaluates the options another host actually reads.
        hostConfigs = mapAttrs (name: _: self.nixosConfigurations.${name}.config) nodes;
        canonUfriiltDriver = inputs.canon-ufriilt-driver;
        dmsPluginSources = {
          avenge = inputs.dms-plugins-avenge;
          nderscore = inputs.dms-plugins-nderscore;
          emojiLauncher = inputs.dms-plugin-emoji-launcher;
          calculator = inputs.dms-plugin-calculator;
          nixPackageRunner = inputs.dms-plugin-nix-package-runner;
          amdGpuMonitor = inputs.dms-plugin-amd-gpu-monitor;
          ambientSound = inputs.dms-plugin-ambient-sound;
          registry = inputs.dux-plugin-registry;
        };
        customPkgs = import ./packages {
          pkgs = stablePkgs;
          inherit
            unstablePkgs
            anduin
            job-scraper
            packageSources
            ;
        };
      };

      nodeDefaults = {
        deployment.targetUser = "nixos-deploy";
      };

      nodes = {
        lorien = {
          isUnstable = false;
          tags = [
            "server"
            "onprem"
          ];
          allowLocalDeployment = false;
          modules = [ ./hosts/lorien ];
        };

        osgiliath = {
          isUnstable = false;
          tags = [
            "server"
            "onprem"
          ];
          allowLocalDeployment = true;
          modules = [ ./hosts/osgiliath ];
        };

        khazad-dum = {
          isUnstable = false;
          tags = [
            "laptop"
            "mobile"
          ];
          allowLocalDeployment = true;
          modules = [
            nixos-hardware.nixosModules.framework-amd-ai-300-series
            ./hosts/khazad-dum
          ];
        };
      };
    in
    {
      colmenaHive = colmena.lib.makeHive self.outputs.colmena;

      colmena = {
        meta = {
          nixpkgs = stablePkgs;
          nodeNixpkgs = mapAttrs (name: node: if node.isUnstable then unstablePkgs else stablePkgs) nodes;
          specialArgs = standardSpecialArgs;
        };

        defaults = nodeDefaults;
      }
      // (mapAttrs (
        name: node:
        { ... }:
        {
          imports = (standardNixosModules node.isUnstable) ++ node.modules;
          deployment = {
            allowLocalDeployment = node.allowLocalDeployment;
            tags = node.tags;
          };
        }
      ) nodes);

      nixosConfigurations =
        (mapAttrs (
          name: node:
          let
            pkgsSource = if node.isUnstable then unstable else nixpkgs;
            pkgs = if node.isUnstable then unstablePkgs else stablePkgs;
          in
          pkgsSource.lib.nixosSystem {
            system = "x86_64-linux";
            specialArgs = standardSpecialArgs;
            modules =
              (standardNixosModules node.isUnstable)
              ++ node.modules
              ++ [
                { nixpkgs.pkgs = pkgs; }
              ];
          }
        ) nodes)
        // {

          # Custom minimal ISO for unattended nixos-anywhere installations
          iso = nixpkgs.lib.nixosSystem {
            system = "x86_64-linux";
            modules = [
              "${nixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
              (
                { pkgs, ... }:
                {
                  boot.kernelPackages = pkgs.linuxPackages_latest;
                  boot.supportedFilesystems = {
                    zfs = nixpkgs.lib.mkForce false;
                  };

                  services.openssh = {
                    enable = true;
                    settings.PermitRootLogin = "yes";
                  };

                  # Set a simple password for ssh login
                  users.users.root.password = "password";
                  # The installer profile sets this to "", which conflicts with the above.
                  users.users.root.initialHashedPassword = nixpkgs.lib.mkForce null;

                  networking.networkmanager.enable = true;

                  environment.systemPackages = with pkgs; [
                    smartmontools
                    e2fsprogs
                  ];
                }
              )
            ];
          };
        };

      packages.x86_64-linux = {
        iso = self.nixosConfigurations.iso.config.system.build.isoImage;
        colmena = colmena.packages.x86_64-linux.colmena;
      }
      // (import ./packages {
        pkgs = stablePkgs;
        inherit
          unstablePkgs
          anduin
          job-scraper
          packageSources
          ;
      });

      # `nix fmt`. nixfmt itself reads stdin when invoked without paths, so use
      # the treefmt wrapper, which walks the tree and formats only *.nix.
      formatter.x86_64-linux = stablePkgs.nixfmt-tree;

      # Everything the repository's own tooling shells out to. `age` and
      # `colmena` are deliberately not in the user profile, so run repository
      # scripts under `nix develop` rather than hunting for missing binaries.
      devShells.x86_64-linux.default = stablePkgs.mkShell {
        name = "nixos-config";
        packages = [
          stablePkgs.python3
          stablePkgs.age
          stablePkgs.nixfmt
          agenix.packages.x86_64-linux.default
          colmena.packages.x86_64-linux.colmena
        ];
      };
    };
}
