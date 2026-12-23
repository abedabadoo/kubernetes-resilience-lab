.PHONY: test demo cluster outage pod-loss autoscaling burst teardown
test:
	python3 -m unittest discover -s tests -v
demo:
	mkdir -p evidence
	python3 -m resilab.experiment --mode baseline --warmup 1 --baseline 4 --fault 4 --recovery 8 --output evidence/local-baseline.json
	python3 -m resilab.experiment --mode hardened --warmup 1 --baseline 4 --fault 4 --recovery 8 --output evidence/local-hardened.json
	python3 -m resilab.compare evidence/local-baseline.json evidence/local-hardened.json --require-outage-hypothesis --output evidence/local-comparison.json
cluster:
	bash scripts/cluster.sh setup
outage:
	bash scripts/cluster.sh run outage
pod-loss:
	bash scripts/cluster.sh run pod-loss
autoscaling:
	bash scripts/cluster.sh autoscaling
burst:
	bash scripts/cluster.sh run burst
teardown:
	bash scripts/cluster.sh teardown
