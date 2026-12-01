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
               description: 'BUILD 构建并校验；DEPLOY 构建后部署独立 Bridge 服务')
        string(name: 'DEPLOY_HOST', defaultValue: '47.116.133.254',
               description: 'Jenkins 可通过 SSH 访问的目标主机，当前为 160 的公网地址')
    }
    environment {
        REGISTRY = ''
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
        stage('Build and validate') {
            steps {
                sh './deploy/build.sh'
            }
        }
        stage('Deploy Bridge') {
            when { expression { params.RELEASE_ACTION == 'DEPLOY' } }
            steps {
                withCredentials([
                    sshUserPrivateKey(credentialsId: 'langfuse-otlp-bridge-ssh',
                                      keyFileVariable: 'SSH_KEY_FILE',
                                      usernameVariable: 'DEPLOY_USER'),
                    file(credentialsId: 'langfuse-otlp-bridge-known-hosts',
                         variable: 'SSH_KNOWN_HOSTS_FILE')
                ]) {
                    sh './deploy/deploy.sh'
                }
            }
        }
    }
}
