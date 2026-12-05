"""servicio fog-control: control plane del nodo fog.

parametros:
    ninguno.

que hace:
    agrupa la aplicacion de fog-control (app/), que recibe de la nube la
    configuracion deseada y los comandos, y los aplica sobre el data plane
    (fog-inferencia y fog-sync) sin tocar su camino de lecturas y decisiones.

retorna:
    nada; es el paquete del servicio.
"""
