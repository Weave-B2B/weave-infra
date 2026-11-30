import json,pathlib,re,sys,textwrap
source=pathlib.Path(sys.argv[1])
out=pathlib.Path(__file__).resolve().parent
raw=source.read_text()
spec=raw.split('\nspec:\n',1)[1]
(out/'rules.generated.yaml').write_text(textwrap.dedent(spec))
names=['WeaveAppContainerRestarting','WeaveAppContainerOOMKilled','WeaveBackendMetricsTargetMissing','WeaveAIMetricsTargetMissing']
blocks={n:re.split(r'\n        - alert:',raw.split('- alert: '+n+'\n',1)[1],maxsplit=1)[0] for n in names}
def expected(n,extra):
 b=blocks[n]; labels={'severity':'warning','environment':'dev','notification':'weave-discord',**extra}
 if n.endswith('TargetMissing'):
  labels.update(application='weave-backend' if 'Backend' in n else 'weave-ai',namespace='weave-dev-backend' if 'Backend' in n else 'weave-dev-ai-agent')
 annotations={}
 for k in ['summary','description']:
  v=re.search(r"^\s+"+k+r": '(.*)'$",b,re.M).group(1)
  v=re.sub(r'{{\s*\$labels\.(\w+)\s*}}',lambda m:labels[m.group(1)],v)
  annotations[k]=v
 return {'exp_labels':labels,'exp_annotations':annotations}
def check(n,t,extra=None):return {'eval_time':t,'alertname':n,'exp_alerts':[] if extra is None else [expected(n,extra)]}
labels={'namespace':'weave-dev-backend','pod':'backend-test','container':'backend'}
suffix='{namespace="weave-dev-backend",pod="backend-test",container="backend",uid="test-uid"}'
r=names[0];o=names[1];tests=[]
tests.append({'name':'restart: normal','interval':'1m','input_series':[{'series':'kube_pod_container_status_restarts_total'+suffix,'values':'0+0x30'}],'alert_rule_test':[check(r,'20m')]})
tests.append({'name':'restart: pending, firing, recovery','interval':'1m','input_series':[{'series':'kube_pod_container_status_restarts_total'+suffix,'values':'0 0 0 1 2 3 3+0x25'}],'alert_rule_test':[check(r,'5m'),check(r,'8m',labels),check(r,'25m')]})
reason='kube_pod_container_status_last_terminated_reason'+suffix[:-1]+',reason="OOMKilled"}'
stamp='kube_pod_container_status_last_terminated_timestamp'+suffix
olabel={**labels,'uid':'test-uid'}
for title,val,ts,expect in [('recent OOM','1+0x20','60+0x20',True),('non OOM','0+0x20','60+0x20',False)]:
 tests.append({'name':'OOM: '+title,'interval':'1m','input_series':[{'series':reason,'values':val},{'series':stamp,'values':ts}],'alert_rule_test':[check(o,'2m',olabel if expect else None),check(o,'12m')]})
tests.append({'name':'OOM: different UID must not join','interval':'1m','input_series':[{'series':reason,'values':'1+0x10'},{'series':stamp.replace('test-uid','other-uid'),'values':'60+0x10'}],'alert_rule_test':[check(o,'2m')]})
for n,app in [(names[2],'weave-backend'),(names[3],'weave-ai')]:
 series='up{application="'+app+'",environment="dev"}'
 tests.append({'name':app+': healthy or scrape failure still has target','interval':'1m','input_series':[{'series':series,'values':'1+0x5 0+0x15'}],'alert_rule_test':[check(n,'5m'),check(n,'15m')]})
 tests.append({'name':app+': disappearance, pending, firing, recovery','interval':'1m','input_series':[{'series':series,'values':'1+0x2 stale _x12 1+0x10'}],'alert_rule_test':[check(n,'6m'),check(n,'8m',{}),check(n,'16m')]})
(out/'rules.test.yaml').write_text(json.dumps({'rule_files':['rules.generated.yaml'],'evaluation_interval':'1m','tests':tests},ensure_ascii=False,indent=2)+'\n')
print(f'{len(tests)} scenarios / '+str(sum(len(t['alert_rule_test']) for t in tests))+' assertions generated')


# 워커 및 관측 도구의 장애·대기·복구 시나리오.
extra_names = [
 'WeaveAppReplicasUnavailable', 'WeavePodPending',
 'WeaveObservabilityDeploymentUnavailable', 'WeaveObservabilityStatefulSetUnavailable',
 'WeaveObservabilityContainerRestarting', 'WeaveObservabilityContainerOOMKilled'
]
blocks.update({n: re.split(r'\n        - alert:', raw.split('- alert: '+n+'\n', 1)[1], maxsplit=1)[0] for n in extra_names})

def series(metric, labels, values):
 return {'series': metric+'{'+','.join(k+'="'+v+'"' for k,v in labels.items())+'}', 'values': values}

worker={'namespace':'weave-dev-ai-agent','deployment':'weave-ai-agent-worker'}
grafana={'namespace':'monitoring','deployment':'weave-monitoring-grafana'}
for title, name, lbl, actual, desired in [
 ('worker replicas', 'WeaveAppReplicasUnavailable', worker, 'kube_deployment_status_replicas_available', 'kube_deployment_spec_replicas'),
 ('Grafana replicas', 'WeaveObservabilityDeploymentUnavailable', grafana, 'kube_deployment_status_replicas_available', 'kube_deployment_spec_replicas'),
 ('Tempo replicas', 'WeaveObservabilityStatefulSetUnavailable', {'namespace':'monitoring','statefulset':'weave-tempo'}, 'kube_statefulset_status_replicas_ready', 'kube_statefulset_replicas')
]:
 tests.append({'name':title+': pending, firing, recovery','interval':'1m','input_series':[series(actual,lbl,'0+0x6 1+0x4'),series(desired,lbl,'1+0x11')],'alert_rule_test':[check(name,'4m'),check(name,'5m',lbl),check(name,'8m')]})
 tests.append({'name':title+': desired zero is intentional','interval':'1m','input_series':[series(actual,lbl,'0+0x10'),series(desired,lbl,'0+0x10')],'alert_rule_test':[check(name,'8m')]})

for ns,pod in [('weave-dev-ai-agent','weave-ai-agent-worker-test'),('monitoring','grafana-test')]:
 lbl={'namespace':ns,'pod':pod,'uid':'new-uid'}
 tests.append({'name':pod+': short Pending, sustained Pending, recovery','interval':'1m','input_series':[series('kube_pod_status_phase',{**lbl,'phase':'Pending'},'1 1 0 0 1+0x6 0+0x3')],'alert_rule_test':[check('WeavePodPending','2m'),check('WeavePodPending','8m'),check('WeavePodPending','9m',lbl),check('WeavePodPending','12m')]})
tests.append({'name':'unrelated namespace excluded','interval':'1m','input_series':[series('kube_pod_status_phase',{'namespace':'other','pod':'other','uid':'other','phase':'Pending'},'1+0x10')],'alert_rule_test':[check('WeavePodPending','8m')]})

for ns,pod,container,restart,oom in [
 ('weave-dev-ai-agent','weave-ai-agent-worker-test','worker','WeaveAppContainerRestarting','WeaveAppContainerOOMKilled'),
 ('monitoring','grafana-test','grafana','WeaveObservabilityContainerRestarting','WeaveObservabilityContainerOOMKilled')
]:
 lbl={'namespace':ns,'pod':pod,'container':container}
 tests.append({'name':container+': restart pending, firing, recovery','interval':'1m','input_series':[series('kube_pod_container_status_restarts_total',{**lbl,'uid':'new-uid'},'0 0 0 1 2 3 3+0x25')],'alert_rule_test':[check(restart,'5m'),check(restart,'8m',lbl),check(restart,'25m')]})
 olbl={**lbl,'uid':'new-uid'}
 reason=series('kube_pod_container_status_last_terminated_reason',{**olbl,'reason':'OOMKilled'},'1+0x20')
 stamp=series('kube_pod_container_status_last_terminated_timestamp',olbl,'60+0x20')
 tests.append({'name':container+': recent OOM and expired record','interval':'1m','input_series':[reason,stamp],'alert_rule_test':[check(oom,'2m',olbl),check(oom,'12m')]})
 if ns=='monitoring':
  tests.append({'name':'monitoring OOM: different UID must not join','interval':'1m','input_series':[reason,series('kube_pod_container_status_last_terminated_timestamp',{**olbl,'uid':'old-uid'},'60+0x20')],'alert_rule_test':[check(oom,'2m')]})

(out/'rules.test.yaml').write_text(json.dumps({'rule_files':['rules.generated.yaml'],'evaluation_interval':'1m','tests':tests},ensure_ascii=False,indent=2)+'\n')
print(f'Expanded suite: {len(tests)} scenarios / '+str(sum(len(t['alert_rule_test']) for t in tests))+' assertions generated')
