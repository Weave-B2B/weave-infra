"""Generate promtool input from the repository HTTP PrometheusRule (Ruby stdlib YAML)."""
import json,pathlib,subprocess
root=pathlib.Path(__file__).resolve().parents[1]
doc=json.loads(subprocess.check_output(['ruby','-ryaml','-rjson','-e','puts JSON.generate(YAML.load_file(ARGV[0]))',str(root/'http-alert-rules.yaml')]))
pathlib.Path(__file__).with_name('http.generated.yaml').write_text(json.dumps(doc['spec'],ensure_ascii=False,indent=2)+'\n')
