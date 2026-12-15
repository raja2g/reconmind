# D15: the app uses prompt v2.0

Reason: 12/12 hard and 15/15 baseline in all 3 full comparison runs, while v1.0 varied.
Caveat: development-set result, no holdout. Rollback: set prompt_version back to v1.0 in config/params.yaml and update the config_params row.
Known gap: seed_config.py without --reset did not overwrite an existing prompt_version row.
