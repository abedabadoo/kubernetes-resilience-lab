import time
import unittest
from resilab.measurement import Sample, Load, classify, summarize, window, recovery, percentile
from resilab.compare import compare

PRODUCT={"id":"sku-001","name":"Mug","price_cents":1200}

def sample(at,outcome="full",latency=10):
    return Sample(at,latency,outcome,200 if outcome in ("full","degraded") else None)

class MeasurementTests(unittest.TestCase):
    def test_full_contract(self):
        self.assertEqual(classify(200,{"product":PRODUCT,"quality":"full","recommendations":["tea"]}),"full")

    def test_degraded_contract(self):
        self.assertEqual(classify(200,{"product":PRODUCT,"quality":"degraded","recommendations":[],"warning":"recommendations_unavailable"}),"degraded")

    def test_bad_200_is_not_success(self):
        self.assertEqual(classify(200,{"quality":"full","recommendations":["tea"]}),"failed")

    def test_blank_recommendations_not_full(self):
        self.assertEqual(classify(200,{"product":PRODUCT,"quality":"full","recommendations":[]}),"failed")

    def test_degraded_requires_explicit_warning(self):
        self.assertEqual(classify(200,{"product":PRODUCT,"quality":"degraded","recommendations":[]}),"failed")

    def test_non_200_not_usable(self):
        self.assertEqual(classify(503,{"product":PRODUCT,"quality":"full","recommendations":["tea"]}),"failed")

    def test_counts_and_denominator_include_drops(self):
        r=summarize([sample(0),sample(1,"degraded"),sample(2,"failed"),sample(3,"client_drop",None)])
        self.assertEqual(r["offered"],4)
        self.assertEqual(r["usable_rate"],.5)
        self.assertEqual(r["full_quality_rate"],.25)
        self.assertEqual(r["client_drop"],1)
        self.assertAlmostEqual(r["availability_burn"],50)
        self.assertAlmostEqual(r["quality_burn"],15)

    def test_late_success_consumes_budget(self):
        r=summarize([sample(0,latency=301),sample(1,latency=10)])
        self.assertEqual(r["usable_rate"],1)
        self.assertEqual(r["timely_usable_rate"],.5)

    def test_no_observations_are_null(self):
        r=summarize([])
        self.assertIsNone(r["timely_usable_rate"])
        self.assertIsNone(r["p99_ms"])

    def test_percentiles_nearest_rank(self):
        self.assertEqual(percentile([10,1,20,3],.5),3)
        self.assertEqual(percentile([10,1,20,3],.99),20)

    def test_bad_slo_rejected(self):
        with self.assertRaises(ValueError): summarize([sample(0)],availability_target=1)

    def test_half_open_window(self):
        self.assertEqual([s.at for s in window([sample(0),sample(1),sample(2)],0,2)],[0,1])

    def test_recovery_requires_streak_not_first_success(self):
        s=[sample(i/10, "failed" if i<20 else "full") for i in range(100)]
        self.assertEqual(recovery(s,0,10),8)

    def test_recovery_censored_when_insufficient_samples(self):
        self.assertIsNone(recovery([sample(0),sample(2),sample(4)],0,8))

    def test_degradation_never_confirms_full_recovery(self):
        self.assertIsNone(recovery([sample(i/10,"degraded") for i in range(100)],0,10))

    def test_recovery_unfinished_last_window_not_counted(self):
        self.assertIsNone(recovery([sample(i/10) for i in range(59)],0,5.9))

    def test_scheduler_records_client_saturation(self):
        def slow(url,offered):
            time.sleep(.06)
            return sample(offered)
        l=Load("unused",100,max_inflight=1,requester=slow).start()
        time.sleep(.21)
        result=l.stop()
        self.assertGreaterEqual(len(result),12)
        self.assertTrue(any(x.outcome=="client_drop" for x in result))
        self.assertTrue(any(x.outcome=="full" for x in result))

    def test_rate_validation(self):
        with self.assertRaises(ValueError): Load("unused",0)
        with self.assertRaises(ValueError): Load("unused",501)

class ComparisonTests(unittest.TestCase):
    def fixture(self, variant, outcome):
        m=summarize([sample(i,outcome) for i in range(25)])
        return {"schema_version":1,"variant":variant,"valid":True,"environment":"local-http",
                "experiment":"outage","configuration":{"rate_rps":15},"phases":{"fault":m},
                "confirmed_full_recovery_s":6,"infrastructure":[]}
    def test_outage_hypothesis_distinguishes_quality(self):
        r=compare(self.fixture("baseline","failed"),self.fixture("hardened","degraded"))
        self.assertTrue(r["outage_hypothesis_supported"])
        self.assertEqual(r["usable_delta_pp"],100)
        self.assertEqual(r["full_quality_delta_pp"],0)

    def test_different_environments_rejected(self):
        b=self.fixture("baseline","failed")
        h=self.fixture("hardened","degraded")
        h["environment"]="kubernetes"
        with self.assertRaises(ValueError): compare(b,h)

    def test_invalid_run_rejected(self):
        b=self.fixture("baseline","failed")
        b["valid"]=False
        with self.assertRaises(ValueError): compare(b,self.fixture("hardened","degraded"))

    def test_comparing_different_rates_rejected(self):
        b=self.fixture("baseline","failed")
        h=self.fixture("hardened","degraded")
        h["configuration"]["rate_rps"]=25
        with self.assertRaises(ValueError): compare(b,h)

    def test_no_fake_outage_hypothesis(self):
        self.assertFalse(compare(self.fixture("baseline","full"),self.fixture("hardened","full"))["outage_hypothesis_supported"])

if __name__=="__main__": unittest.main()
