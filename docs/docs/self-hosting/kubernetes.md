# Kubernetes

!!! warning
    If you're self hosting, we strongly suggest you stick to tagged releases, and don't follow `main` or `latest`

    Follow the GitHub releases, and please read the notes for each release. Most of the time, upgrades can occur without any manual intervention.

    We can't guarantee that all updates will apply cleanly, and some may require some extra steps.

You could host your own Atuin server using the Kubernetes platform.

Create a private `secrets.yaml` file. Set a unique, non-empty database
password before you apply the Secret. Keep this file out of version control.
Atuin reads the password from the mounted Secret file. Use a server
release that supports `ATUIN_DB_PASSWORD_FILE`.

If you already have an immutable Secret with a password in `ATUIN_DB_URI`,
create a new Secret under a different name. Keep the existing database
password in `ATUIN_DB_PASSWORD` and remove it from the URI. Update every
Secret reference, including the volume and any backup jobs, then apply
the deployments. Check that Atuin connects before you retire the old
Secret. Changing the Secret alone does not rotate an existing PostgreSQL
password.

The example below runs PostgreSQL as a separate Service named `postgres`.
The repository's `k8s/atuin.yaml` runs PostgreSQL in the same pod as Atuin,
so use the loopback address in `k8s/secrets.yaml` for that deployment.

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: atuin-secrets
type: Opaque
stringData:
  ATUIN_DB_USERNAME: atuin
  # Set a unique password before applying this Secret. Keep the filled file private.
  ATUIN_DB_PASSWORD: ""
  ATUIN_DB_URI: "postgres://atuin@postgres:5432/atuin"
immutable: true
```

Create an `atuin.yaml` file for the Atuin server. As with the Docker image, there is no `latest` tag, so substitute the "LATEST TAGGED RELEASE" from the [releases page](https://github.com/atuinsh/atuin/releases):

```yaml
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: postgres
spec:
  replicas: 1
  strategy:
    type: Recreate # This is important to ensure duplicate pods don't run and cause corruption
  selector:
    matchLabels:
      io.kompose.service: postgres
  template:
    metadata:
      labels:
        io.kompose.service: postgres
    spec:
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 60
      containers:
        - name: postgresql
          image: postgres:14
          ports:
            - containerPort: 5432
          env:
            - name: POSTGRES_DB
              value: atuin
            - name: POSTGRES_PASSWORD
              valueFrom:
                secretKeyRef:
                  name: atuin-secrets
                  key: ATUIN_DB_PASSWORD
                  optional: false
            - name: POSTGRES_USER
              valueFrom:
                secretKeyRef:
                  name: atuin-secrets
                  key: ATUIN_DB_USERNAME
                  optional: false
          resources:
            requests:
              ephemeral-storage: 100Mi
              cpu: 100m
              memory: 100Mi
            limits:
              ephemeral-storage: 1Gi
              cpu: 250m
              memory: 600Mi
          volumeMounts:
            - mountPath: /var/lib/postgresql/data/
              name: database
      volumes:
        - name: database
          persistentVolumeClaim:
            claimName: database
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: atuin
spec:
  replicas: 1
  selector:
    matchLabels:
      io.kompose.service: atuin
  template:
    metadata:
      labels:
        io.kompose.service: atuin
    spec:
      automountServiceAccountToken: false
      containers:
        - args:
            - start
          env:
            - name: ATUIN_DB_URI
              valueFrom:
                secretKeyRef:
                  name: atuin-secrets
                  key: ATUIN_DB_URI
                  optional: false
            - name: ATUIN_DB_PASSWORD_FILE
              value: /run/secrets/atuin/ATUIN_DB_PASSWORD
            - name: ATUIN_HOST
              value: 0.0.0.0
            - name: ATUIN_PORT
              value: "8888"
            - name: ATUIN_OPEN_REGISTRATION
              value: "true"
          image: ghcr.io/atuinsh/atuin:<LATEST TAGGED RELEASE>
          name: atuin
          ports:
            - containerPort: 8888
          resources:
            limits:
              ephemeral-storage: 1Gi
              cpu: 250m
              memory: 1Gi
            requests:
              ephemeral-storage: 100Mi
              cpu: 250m
              memory: 1Gi
          volumeMounts:
            - mountPath: /run/secrets/atuin
              name: atuin-secrets
              readOnly: true
            - mountPath: /config
              name: atuin-claim0
      volumes:
        - name: atuin-secrets
          secret:
            secretName: atuin-secrets
            items:
              - key: ATUIN_DB_PASSWORD
                path: ATUIN_DB_PASSWORD
        - name: atuin-claim0
          persistentVolumeClaim:
            claimName: atuin-claim0
---
apiVersion: v1
kind: Service
metadata:
  labels:
    io.kompose.service: atuin
  name: atuin
spec:
  type: NodePort
  ports:
    - name: "8888"
      port: 8888
      nodePort: 30530
  selector:
    io.kompose.service: atuin
---
apiVersion: v1
kind: Service
metadata:
  labels:
    io.kompose.service: postgres
  name: postgres
spec:
  type: ClusterIP
  selector:
    io.kompose.service: postgres
  ports:
    - protocol: TCP
      port: 5432
      targetPort: 5432
---
kind: PersistentVolume
apiVersion: v1
metadata:
  name: database-pv
  labels:
    app: database
    type: local
spec:
  storageClassName: manual
  capacity:
    storage: 300Mi
  accessModes:
    - ReadWriteOnce
  hostPath:
    path: "/Users/firstname.lastname/.kube/database"
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  labels:
    io.kompose.service: database
  name: database
spec:
  storageClassName: manual
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 300Mi
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  labels:
    io.kompose.service: atuin-claim0
  name: atuin-claim0
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 10Mi
```

Finally, you may want to use a separate namespace for Atuin, by creating a [`namespaces.yaml`](https://github.com/atuinsh/atuin/blob/main/k8s/namespaces.yaml) file:

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: atuin-namespace
  labels:
    name: atuin
```

Note that this configuration will store the database folder _outside_ the Kubernetes cluster, in the folder `/Users/firstname.lastname/.kube/database` of the host system by configuring the `storageClassName` to be `manual`. In a real enterprise setup, you would probably want to store the database content permanently in the cluster, and not in the host system.

Deploy the Atuin server using `kubectl`:

```shell
  kubectl apply -f ./namespaces.yaml
  kubectl apply -n atuin-namespace \
                -f ./secrets.yaml \
                -f ./atuin.yaml
```

## Service links

Kubernetes gives each pod environment variables for every
[Service](https://kubernetes.io/docs/concepts/services-networking/service/#environment-variables)
in its namespace. For the Service named `atuin` above, that includes
`ATUIN_PORT=tcp://<cluster IP>:8888`, which isn't a port number. Since
`ATUIN_*` variables override `server.toml`, the server ignores an
`ATUIN_PORT` of that form with a warning, and uses `port` from `server.toml`
or the default, 8888. The other variables a service link sets, such as
`ATUIN_SERVICE_HOST`, match no setting.

To choose the port yourself, set `ATUIN_PORT` in the container's `env`, as
`atuin.yaml` does, which takes precedence over the service link. Or turn
service links off for the pod:

```yaml
spec:
  template:
    spec:
      enableServiceLinks: false
```

## Creating backups of the Postgres database

Now you're up and running it's a good time to think about backups.

You can create a [`CronJob`](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) which uses [`pg_dump`](https://www.postgresql.org/docs/current/app-pgdump.html) to create a backup of the database. This example runs weekly and dumps to the local disk on the node.

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: atuin-db-backup
spec:
  schedule: "0 0 * * 0" # Run every Sunday at midnight
  jobTemplate:
    spec:
      template:
        spec:
          automountServiceAccountToken: false
          containers:
          - name: atuin-db-backup-pg-dump
            image: postgres:14
            command: [
              "/bin/bash",
              "-c",
              "pg_dump --host=postgres --username=atuin --format=c --file=/backup/atuin-backup-$(date +'%Y-%m-%d').pg_dump",
            ]
            env:
              - name: PGPASSWORD
                valueFrom:
                  secretKeyRef:
                    name: atuin-secrets
                    key: ATUIN_DB_PASSWORD
                    optional: false
            volumeMounts:
            - name: backup-volume
              mountPath: /backup
          restartPolicy: OnFailure
          volumes:
          - name: backup-volume
            hostPath:
              path: /somewhere/on/node/for/database-backups
              type: Directory
```

Configure/update the example `yaml` with the following:
- Set a more or less frequent schedule with the `schedule` property.
- Replace `/somewhere/on/node/for/database-backups` with a path on your node or reconfigure to use a `PersistentVolume` instead of `hostPath`.
- `--format=c` outputs a format that can be restored with `pg_restore`. Use [`plain`](https://www.postgresql.org/docs/current/app-pgdump.html) if you want `.sql` files outputted instead.
