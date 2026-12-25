"""Retain GET response identities before puresnmp's Python wrapper drops them."""
from puresnmp import Client
from puresnmp.pdu import GetRequest

class InvalidGetResponse(ValueError):
    reason_code = "invalid_response"

class VerifiedGetClient(Client):
    async def _send(self, pdu, request_id):
        response = await super()._send(pdu, request_id)
        if type(pdu) is not GetRequest:
            return response
        expected = pdu.value.varbinds
        received = response.value.varbinds
        if len(received) != len(expected):
            raise InvalidGetResponse("Unexpected GET response length")
        if all(a.oid == b.oid for a, b in zip(expected, received)):
            return response
        by_oid = {binding.oid: binding for binding in received}
        if len(by_oid) != len(received) or set(by_oid) != {binding.oid for binding in expected}:
            raise InvalidGetResponse("Unexpected or duplicate GET response OID")
        received[:] = [by_oid[binding.oid] for binding in expected]
        return response
