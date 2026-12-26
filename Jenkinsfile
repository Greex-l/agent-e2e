// A scheduled parent build. Child pytest processes share no browser state.
pipeline {
    agent any
    options {
        disableConcurrentBuilds()
        timeout(time: 90, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '14'))
    }
    triggers { cron('H H * * *') }
    parameters {
        choice(name: 'VARIANT', choices: ['intermittent', 'base', 'drift', 'bug'], description: 'Local shop version')
        choice(name: 'MODEL_PROVIDER', choices: ['reference', 'local', 'openai'], description: 'Repair proposal source')
        string(name: 'GIT_REF', defaultValue: '', description: 'Optional pinned commit, tag or branch for child jobs')
        string(name: 'FEATURE', defaultValue: 'shop', description: 'Child manifest feature label')
        string(name: 'WORKERS', defaultValue: '3', description: 'Browser concurrency, 1 to 16')
        string(name: 'REPAIR_WORKERS', defaultValue: '1', description: 'Simultaneous isolated repair checks, up to 8 and no more than WORKERS')
        string(name: 'SHARDS', defaultValue: '6', description: 'Number of process shards')
        string(name: 'BASKETS', defaultValue: '9', description: 'Additional API scenarios, 0 to 100')
        string(name: 'GOAL', defaultValue: '3', description: 'Consecutive green waves')
        string(name: 'PROBE', defaultValue: '2', description: 'Initial samples per case')
        booleanParam(name: 'PREPARE', defaultValue: true, description: 'Install project and browser into an isolated environment')
    }
    environment {
        PYTHONUTF8 = '1'
        PYTHONUNBUFFERED = '1'
    }
    stages {
        stage('Pin revision') {
            steps {
                script {
                    if (params.GIT_REF && params.GIT_REF.trim()) {
                        checkout([$class: 'GitSCM',
                                  branches: [[name: params.GIT_REF]],
                                  extensions: scm.extensions,
                                  userRemoteConfigs: scm.userRemoteConfigs])
                    }
                }
            }
        }
        stage('Prepare') {
            steps {
                script {
                    if (isUnix()) {
                        sh 'python3 tools/ci.py prepare'
                    } else {
                        bat 'python tools/ci.py prepare'
                    }
                }
            }
        }
        stage('Index knowledge') {
            steps {
                script {
                    if (isUnix()) {
                        sh 'python3 tools/ci.py index'
                    } else {
                        bat 'python tools/ci.py index'
                    }
                }
            }
        }
        stage('Probe, repair and verify') {
            steps {
                script {
                    if (isUnix()) {
                        sh 'python3 tools/ci.py maintain'
                    } else {
                        bat 'python tools/ci.py maintain'
                    }
                }
            }
            post {
                always {
                    archiveArtifacts artifacts: 'ci-summary.json, child-manifest.json, artifacts/**/maintenance.json', allowEmptyArchive: true, onlyIfSuccessful: false
                }
            }
        }
    }
}
