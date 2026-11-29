.PHONY: results check-results reproduce

results:
	python3 -m toolstrike.results build
	python3 -m toolstrike.execution build
	python3 -m toolstrike.policy build
	python3 -m toolstrike.results_report build
	python3 -m toolstrike.thinking_compare build

check-results:
	cd results/raw && sha256sum -c --quiet SHA256SUMS
	python3 -m toolstrike.results check
	python3 -m toolstrike.execution check
	python3 -m toolstrike.policy check
	python3 -m toolstrike.results_report check
	python3 -m toolstrike.thinking_compare check

reproduce: results
	@echo "Static map regenerated from the unchanged scorer. Agent and model runs are not part of this target."
