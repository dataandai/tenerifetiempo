FROM flink:2.2.2-java17
ADD --chmod=644 --checksum=sha256:f3db8802b23523d6dbc2142ac6c6a5fecdc99881b24d5e1db82256aa32568b6e \
    https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-kafka/5.1.0-2.2/flink-sql-connector-kafka-5.1.0-2.2.jar \
    /opt/flink/lib/
COPY submit.sh /opt/tenerife/
COPY job.sql /opt/tenerife/
# A new named volume takes over this owner.
USER root
RUN install -d -o flink -g flink /checkpoints
USER flink
