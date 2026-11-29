{{/* Common labels. */}}
{{- define "seatsurge.labels" -}}
app.kubernetes.io/part-of: seatsurge
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/* Selector labels for one app: (dict "name" $name "root" $) */}}
{{- define "seatsurge.selector" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end }}

{{- define "seatsurge.fullname" -}}
{{- printf "seatsurge-%s" .name -}}
{{- end }}

{{- define "seatsurge.image" -}}
{{- printf "%s%s:%s" .root.Values.global.imageRegistry .app.image (.app.tag | default .root.Values.global.imageTag) -}}
{{- end }}

{{/* Environment for a backend app: shared settings, data store addresses, app env, secrets. */}}
{{- define "seatsurge.env" -}}
{{- $v := .root.Values -}}
- name: SERVICE_NAME
  value: {{ .serviceName | quote }}
- name: ENVIRONMENT
  value: {{ $v.global.environment | quote }}
- name: LOG_LEVEL
  value: {{ $v.global.logLevel | quote }}
{{- if not .app.noBackendEnv }}
- name: DB_HOST
  value: {{ $v.datastores.postgres.host | quote }}
- name: DB_PORT
  value: {{ $v.datastores.postgres.port | quote }}
- name: DB_NAME
  value: {{ $v.datastores.postgres.database | quote }}
- name: REDIS_HOST
  value: {{ $v.datastores.redis.host | quote }}
- name: REDIS_PORT
  value: {{ $v.datastores.redis.port | quote }}
- name: REDIS_PASSWORD
  valueFrom: { secretKeyRef: { name: {{ $v.secrets.name }}, key: redis-password } }
{{- range $k, $val := $v.shared }}
- name: {{ $k }}
  value: {{ $val | quote }}
{{- end }}
{{- end }}
{{- if .app.rabbitmq }}
- name: RABBITMQ_HOST
  value: {{ $v.datastores.rabbitmq.host | quote }}
- name: RABBITMQ_PORT
  value: {{ $v.datastores.rabbitmq.port | quote }}
- name: RABBITMQ_USER
  valueFrom: { secretKeyRef: { name: {{ $v.secrets.name }}, key: rabbitmq-user } }
- name: RABBITMQ_PASSWORD
  valueFrom: { secretKeyRef: { name: {{ $v.secrets.name }}, key: rabbitmq-password } }
{{- end }}
{{- range $k, $val := .app.env }}
- name: {{ $k }}
  value: {{ $val | quote }}
{{- end }}
{{- range $k, $key := .app.secretEnv }}
- name: {{ $k }}
  valueFrom: { secretKeyRef: { name: {{ $v.secrets.name }}, key: {{ $key }} } }
{{- end }}
{{- end }}
