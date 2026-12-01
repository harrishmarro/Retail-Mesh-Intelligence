# Rule: a CustomerIdentityLink yields rm:sameCustomerAs only when it is
# Verified and has not been revoked. Pending and Revoked links are kept as
# evidence but never merge customers. OWL RL reasoning then adds the
# symmetric/transitive closure declared in the ontology.
PREFIX rm: <https://example.org/retail-mesh/vocab#>
INSERT { ?a rm:sameCustomerAs ?b }
WHERE {
  ?link a rm:CustomerIdentityLink ;
        rm:verificationStatus "Verified" ;
        rm:accountA ?a ;
        rm:accountB ?b .
  FILTER NOT EXISTS { ?link rm:revokedAt ?revoked }
}
