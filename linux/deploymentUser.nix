{
  config,
  lib,
  pkgs,
  globalVars,
  ...
}:
let
  cfg = config.agindin.deployment;

  deployKeys = [
    globalVars.keys.khazad-dumDeploy
  ]
  # Added once osgiliathNixosDeploy is set in common/variables.nix
  ++ lib.optional (globalVars.keys ? osgiliathNixosDeploy) globalVars.keys.osgiliathNixosDeploy;

  deployWrapper = pkgs.writeShellScript "deploy-wrapper" ''
      export PATH="/run/wrappers/bin:$PATH"
      
      # Log all attempts
      echo "$(date -Iseconds) deploy: $SSH_ORIGINAL_COMMAND" >> /var/lib/nixos-deploy/commands.log
      
      # Must have a command
      [[ -z "''${SSH_ORIGINAL_COMMAND:-}" ]] && exit 1
      
      # Allowlist of command prefixes
      case "$SSH_ORIGINAL_COMMAND" in
        "readlink -f /run/current-system"|"readlink -f /nix/var/nix/profiles/system")
          exec ${pkgs.coreutils}/bin/readlink -f "''${SSH_ORIGINAL_COMMAND#readlink -f }"
          ;;
        "nix-daemon --stdio")
          exec ${pkgs.nix}/bin/nix-daemon --stdio
          ;;
        "nix-env --version")
          exec ${pkgs.nix}/bin/nix-env --version
          ;;
        "nix --version")
          exec ${pkgs.nix}/bin/nix --version
          ;;
        "nix-store --version")
          exec ${pkgs.nix}/bin/nix-store --version
          ;;
        "nix copy"*|"nix-copy-closure "*|"nix-store --realise "*|"nix-store -r "*)
          exec bash -c "$SSH_ORIGINAL_COMMAND"
          ;;
        "sudo -H -- nix-env --profile /nix/var/nix/profiles/system --set /nix/store/"*)
          exec /run/wrappers/bin/sudo -H -- ${pkgs.nix}/bin/nix-env ''${SSH_ORIGINAL_COMMAND#sudo -H -- nix-env }
          ;;
        "sudo /nix/store/"*"-nixos-system-"*"/bin/switch-to-configuration "*)
          exec /run/wrappers/bin/sudo ''${SSH_ORIGINAL_COMMAND#sudo }
          ;;
        "sudo -H -- /nix/store/"*"-nixos-system-"*"/bin/switch-to-configuration "*)
          exec /run/wrappers/bin/sudo -H -- ''${SSH_ORIGINAL_COMMAND#sudo -H -- }
          ;;
        *)
          echo "Denied: $SSH_ORIGINAL_COMMAND" >&2
          exit 1
          ;;
    esac
  '';

  # Format keys with restrictions
  restrictedKeys = map (
    key:
    ''command="${deployWrapper}",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ${key}''
  ) deployKeys;

in
{
  options.agindin.deployment.additionalKeys = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = ''
      Additional unrestricted SSH authorized keys for the nixos-deploy user.
      Use this only on the host acting as the Colmena controller (osgiliath),
      not in the shared module, so that CI keys do not grant access to every machine.
    '';
  };

  config = {
    users.users.nixos-deploy = {
      isNormalUser = true;
      uid = 1100;
      group = "nixos-deploy";
      extraGroups = [ "wheel" ];
      home = "/var/lib/nixos-deploy";
      createHome = true;
      openssh.authorizedKeys.keys = restrictedKeys ++ cfg.additionalKeys;
      shell = "${pkgs.bash}/bin/bash";
      hashedPassword = "!"; # lock account to prevent password auth
    };
    users.groups.nixos-deploy = {
      gid = 1100;
    };

    nix.settings.trusted-users = [ "nixos-deploy" ];

    security.sudo-rs.extraRules = [
      {
        users = [ "nixos-deploy" ];
        commands = [
          {
            # Only allow running the activation script and switching configs
            command = "/nix/store/*-nixos-system-*/bin/switch-to-configuration";
            options = [ "NOPASSWD" ];
          }
          {
            # Allow nix commands needed for deployment
            command = "${config.nix.package}/bin/nix-env";
            options = [ "NOPASSWD" ];
          }
          {
            command = "${config.nix.package}/bin/nix-store";
            options = [ "NOPASSWD" ];
          }
          {
            command = "${config.nix.package}/bin/nix-daemon";
            options = [ "NOPASSWD" ];
          }
          {
            command = "${config.nix.package}/bin/nix";
            options = [ "NOPASSWD" ];
          }
        ];
      }
    ];

    # Ensure the deploy user can write to its home for SSH known_hosts etc.
    systemd.tmpfiles.rules = [
      "d /var/lib/nixos-deploy 0700 nixos-deploy nixos-deploy -"
      "d /var/lib/nixos-deploy/.ssh 0700 nixos-deploy nixos-deploy -"
      "f /var/lib/nixos-deploy/commands.log 0600 nixos-deploy nixos-deploy - -"
    ];

    # Persist the deploy user's home (audit log + SSH known_hosts) with correct
    # ownership. Persisting the whole *directory* — rather than commands.log as a
    # standalone file — is what makes the log writable: the file-level persist put
    # the /persist target under a root-owned parent, so the wrapper (running as
    # nixos-deploy) got EACCES appending to it. A directory persist lets us own
    # the persistent copy.
    environment.persistence = lib.mkIf config.agindin.impermanence.enable {
      "/persist".directories = [
        {
          directory = "/var/lib/nixos-deploy";
          user = "nixos-deploy";
          group = "nixos-deploy";
          mode = "0700";
        }
      ];
    };
  };
}
