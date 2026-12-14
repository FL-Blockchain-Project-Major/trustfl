from packages.crypto.trustfl_crypto.merkle import MerkleTree
from scripts.verify_round import main as verify_round_main


def test_merkle_tree_inclusion_proof_and_tamper_detection():
    items = ["0xhash_b", "0xhash_a", "0xhash_c"]
    tree = MerkleTree(items)
    for item in items:
        proof = tree.get_proof(item)
        assert MerkleTree.verify_proof(item, proof, tree.root_hex) is True
        assert MerkleTree.verify_proof("0xtampered", proof, tree.root_hex) is False


def test_verify_round_cli_passes_and_fails():
    tree = MerkleTree(["u1", "u2"])
    assert verify_round_main(["--round-id", "1", "--expected-root", tree.root_hex, "--hashes", "u2", "u1"]) == 0
    assert verify_round_main(["--round-id", "1", "--expected-root", "00" * 32, "--hashes", "u1", "u2"]) == 1
