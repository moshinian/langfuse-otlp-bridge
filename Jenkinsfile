// Job 使用 Pipeline from SCM：分支 */main，Script Path 为 Jenkinsfile。
pipeline {
    agent any
    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()
        timestamps()
        timeout(time: 30, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }
    parameters {
        choice(name: 'RELEASE_ACTION', choices: ['BUILD', 'DEPLOY'],
               description: 'BUILD 构建校验并推送 API / Collector 镜像；DEPLOY 构建后发布独立 Stack')
    }
    environment {
        PUSH_REGISTRY = 'crpi-g8f4rddthb8kunvz.cn-shanghai.personal.cr.aliyuncs.com'
        RUNTIME_REGISTRY = 'crpi-g8f4rddthb8kunvz-vpc.cn-shanghai.personal.cr.aliyuncs.com'
        REGISTRY_NAMESPACE = 'suuntocnaitest'
        SWARM_MANAGER = '172.18.0.150'
        WORKER_HOST = '172.18.0.161'
        WORKER_NODE = 'suuntotest-ai-langfuse'
        BRIDGE_CLOUD_NETWORK = 'suunto_net'
        BRIDGE_PUBLISHED_PORT = '8443'
        BRIDGE_CLOUD_AUTH_SERVICE = 'cloud-application-apiextension'
        CONTROL_DIR = '/workspace/langfuse-otlp-bridge-deploy'
    }
    stages {
        stage('Checkout') {
            steps {
                script {
                    def source = checkout scm
                    env.BRIDGE_VERSION = "${source.GIT_COMMIT.take(12)}-${env.BUILD_NUMBER}"
                    currentBuild.description = "${params.RELEASE_ACTION} ${env.BRIDGE_VERSION}"
                }
            }
        }
        stage('Build and push') {
            steps {
                withCredentials([usernamePassword(credentialsId: 'Aliyun-ACR',
                                  usernameVariable: 'ACR_USERNAME', passwordVariable: 'ACR_PASSWORD')]) {
                    sh '''#!/usr/bin/env bash
set -euo pipefail
set +x
DOCKER_CONFIG=$(mktemp -d)
export DOCKER_CONFIG
trap 'rm -rf "$DOCKER_CONFIG"' EXIT
printf '%s' "$ACR_PASSWORD" | docker login "$PUSH_REGISTRY" -u "$ACR_USERNAME" --password-stdin
REGISTRY="$PUSH_REGISTRY/$REGISTRY_NAMESPACE" ./deploy/build.sh
'''
                }
            }
        }
        stage('Deploy Bridge') {
            when { expression { params.RELEASE_ACTION == 'DEPLOY' } }
            steps {
                withCredentials([
                    file(credentialsId: 'langfuse-otlp-bridge-test-env', variable: 'BRIDGE_ENV_FILE'),
                    file(credentialsId: 'suunto-agent-1030-worker-ssh', variable: 'WORKER_KEY_FILE'),
                    usernamePassword(credentialsId: 'Aliyun-ACR',
                                     usernameVariable: 'ACR_USERNAME', passwordVariable: 'ACR_PASSWORD')
                ]) {
                    sh '''#!/usr/bin/env bash
set -euo pipefail
set +x
umask 077
mkdir -p .bridge-release
chmod 700 .bridge-release
cp deploy/stack.yml deploy/deploy.sh .bridge-release/
cp "$BRIDGE_ENV_FILE" .bridge-release/runtime.env
cp "$WORKER_KEY_FILE" .bridge-release/worker-key
printf '%s' "$ACR_USERNAME" > .bridge-release/registry-user
printf '%s' "$ACR_PASSWORD" > .bridge-release/registry-password
printf '%s %s %s %s %s %s %s %s %s\n' "$BRIDGE_VERSION" "$SWARM_MANAGER" "$WORKER_HOST" "$WORKER_NODE" "$RUNTIME_REGISTRY" "$REGISTRY_NAMESPACE" "$BRIDGE_CLOUD_NETWORK" "$BRIDGE_PUBLISHED_PORT" "$BRIDGE_CLOUD_AUTH_SERVICE" > .bridge-release/release
'''
                    sshPublisher(continueOnError: false, failOnError: true,
                        publishers: [sshPublisherDesc(configName: 'Suunto-APP-Cloud-China',
                            verbose: false, transfers: [
                                sshTransfer(execCommand: "umask 077; mkdir -p ${env.CONTROL_DIR}/incoming/${env.BRIDGE_VERSION}; chmod 700 ${env.CONTROL_DIR}/incoming/${env.BRIDGE_VERSION}",
                                            execTimeout: 60000, usePty: false),
                                sshTransfer(sourceFiles: '.bridge-release/**', removePrefix: '.bridge-release',
                                            remoteDirectory: "${env.CONTROL_DIR}/incoming/${env.BRIDGE_VERSION}",
                                            execCommand: "bash ${env.CONTROL_DIR}/incoming/${env.BRIDGE_VERSION}/deploy.sh relay ${env.CONTROL_DIR}/incoming/${env.BRIDGE_VERSION}",
                                            execTimeout: 600000, usePty: false)
                            ])])
                }
            }
        }
    }
    post {
        always {
            sh 'rm -rf -- .bridge-release'
        }
    }
}
