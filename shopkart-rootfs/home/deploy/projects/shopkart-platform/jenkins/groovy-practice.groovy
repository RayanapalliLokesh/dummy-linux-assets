// Run in Jenkins "Script Console" or with `groovy groovy-practice.groovy`
def services = ['order-service': 3, 'catalog-service': 2, 'payment-service': 2]
services.each { name, replicas -> println "${name.padRight(18)} replicas=${replicas}" }
def total = services.values().sum()
assert total == 7
def failed = new File('/var/lib/jenkins/jobs/order-service/builds/142/log').readLines().findAll { it =~ /ERROR|FAILURE/ }
println "errors in build 142: ${failed.size()}"
// closures, maps, GStrings, safe navigation, elvis
def env = [:]
println "branch=${env.BRANCH_NAME ?: 'main'} commit=${env.GIT_COMMIT?.take(8)}"
