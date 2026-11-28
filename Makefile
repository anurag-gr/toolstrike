.PHONY: results check-results reproduce

results:
	python3 -m toolstrike.results build
	python3 -m toolstrike.execution build
	python3 -m toolstrike.results_report build

check-results:
	python3 -m toolstrike.results check
	python3 -m toolstrike.execution check
	python3 -m toolstrike.results_report check

reproduce: results
	@echo "Static map regenerated from the unchanged scorer. Agent and model runs are not part of this target."
