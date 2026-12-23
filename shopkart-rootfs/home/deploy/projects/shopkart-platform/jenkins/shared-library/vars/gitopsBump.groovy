// Updates the image tag in the GitOps overlay; Argo CD picks it up.
def call(Map args) {
    String overlay = "k8s/overlays/${args.env}/kustomization.yaml"
    withCredentials([sshUserPrivateKey(credentialsId: 'github-deploy-key', keyFileVariable: 'KEY')]) {
        sh """
          set -e
          export GIT_SSH_COMMAND="ssh -i \$KEY -o StrictHostKeyChecking=accept-new"
          git config user.email ci@shopkart.example && git config user.name shopkart-ci
          yq -i '(.images[] | select(.name == "*${args.app}")).newTag = "${args.tag}"' ${overlay}
          git commit -am "deploy(${args.env}): ${args.app} ${args.tag} [skip ci]"
          git push origin HEAD:main
        """
    }
}
