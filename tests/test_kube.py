import unittest
from unittest.mock import Mock
from resilab.kube import Cluster, LABEL

class KubernetesGuardTests(unittest.TestCase):
    def fixture(self):
        c=Cluster.__new__(Cluster)
        c.apps="/apis/apps/v1/namespaces/resilab-hardened/deployments"
        c.pods="/api/v1/namespaces/resilab-hardened/pods"
        c.call=Mock(return_value={"metadata":{"labels":{LABEL:"resilience-lab"}}})
        return c

    def test_unlabelled_deployment_is_refused(self):
        c=self.fixture()
        c.call.return_value={"metadata":{"labels":{}}}
        with self.assertRaises(RuntimeError): c.scale(0)
        self.assertEqual(c.call.call_count,1)

    def test_arbitrary_deployment_is_refused(self):
        c=self.fixture()
        with self.assertRaises(ValueError): c.deployment("payment")
        c.call.assert_not_called()

    def test_scale_targets_only_recommendations(self):
        c=self.fixture()
        c.scale(0)
        c.call.assert_called_with(c.apps+"/recommendations/scale","PATCH",{"spec":{"replicas":0}},"application/merge-patch+json")

    def test_scale_bounds(self):
        c=self.fixture()
        with self.assertRaises(ValueError): c.scale(20)
        self.assertEqual(c.call.call_count,1)

    def test_pod_delete_uses_uid_precondition(self):
        c=self.fixture()
        c.ready_catalog=lambda:[{"metadata":{"name":"catalog-abc","uid":"uid-old"}}]
        uid,count=c.delete_catalog()
        self.assertEqual((uid,count),("uid-old",1))
        c.call.assert_called_with(c.pods+"/catalog-abc","DELETE",{"apiVersion":"v1","kind":"DeleteOptions","gracePeriodSeconds":0,"preconditions":{"uid":"uid-old"}})

    def test_no_ready_pod_no_deletion(self):
        c=self.fixture()
        c.ready_catalog=lambda:[]
        with self.assertRaises(RuntimeError): c.delete_catalog()
        self.assertEqual(c.call.call_count,1)

if __name__=="__main__": unittest.main()
