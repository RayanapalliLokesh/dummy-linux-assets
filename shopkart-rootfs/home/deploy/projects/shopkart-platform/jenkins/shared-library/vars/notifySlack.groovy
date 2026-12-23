def call(Map args = [:]) {
    String color = args.status == 'SUCCESS' ? 'good' : 'danger'
    String msg = "${args.status}: ${env.JOB_NAME} #${env.BUILD_NUMBER} (<${env.BUILD_URL}|open>)"
    slackSend(channel: '#shopkart-deploys', color: color, message: msg)
}
